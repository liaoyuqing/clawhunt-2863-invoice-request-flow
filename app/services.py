"""Business service for the invoice-request flow.

All rules live here so the HTTP layer stays a thin translation and the same
code can be driven from a worker or a CLI. Each public method takes a Session
and an Actor and is responsible for its own commits.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.adapters import AdapterLine, IssueCommand, get_adapter, tax_from_inclusive
from app.config import get_settings
from app.enums import (
    ALLOWED_TRANSITIONS,
    InstallmentCategory,
    InstallmentInvoiceStatus,
    RequestStatus,
    SettlementStatus,
)
from app.errors import (
    AdapterFailure,
    BillingProfileIncomplete,
    Conflict,
    DepositNotInvoiceable,
    Forbidden,
    InstallmentNotSelectable,
    InvalidStateTransition,
    NotFound,
    PaymentNotSettled,
    TimingModeMismatch,
    ValidationFailed,
)
from app.iam import Actor, require_creator, require_finance
from app.models import (
    BillingProfile,
    Installment,
    InvoiceAdapterSettings,
    InvoiceItemMapping,
    InvoiceRequest,
    InvoiceRequestEvent,
    InvoiceRequestInstallment,
    InvoiceRequestItem,
)

SELLER_NAME = "Membership Space Operations (fictional)"


def utcnow() -> datetime:
    return datetime.now(UTC)


def next_request_no(session: Session, org_id: uuid.UUID) -> str:
    """Allocate a human-readable request number, retrying on the rare clash."""

    prefix = get_settings().request_no_prefix
    stamp = utcnow().strftime("%Y%m%d")
    for _ in range(8):
        candidate = f"{prefix}-{stamp}-{secrets.token_hex(3).upper()}"
        clash = session.scalar(
            select(InvoiceRequest.id).where(
                InvoiceRequest.org_id == org_id, InvoiceRequest.request_no == candidate
            )
        )
        if clash is None:
            return candidate
    raise Conflict("could not allocate a request number")


def _record(
    session: Session,
    request: InvoiceRequest,
    event: str,
    from_status: str | None,
    to_status: str | None,
    actor: Actor | None,
    note: str | None = None,
) -> None:
    session.add(
        InvoiceRequestEvent(
            org_id=request.org_id,
            site_id=request.site_id,
            request_id=request.id,
            event=event,
            from_status=from_status,
            to_status=to_status,
            actor_id=actor.actor_id if actor else None,
            actor_role=actor.role if actor else None,
            note=note,
            created_by=actor.actor_id if actor else None,
        )
    )


def _transition(session: Session, request: InvoiceRequest, target: str, actor: Actor | None, note: str | None = None) -> None:
    """Move a request along a legal edge or raise 409."""

    current = request.status
    if target not in ALLOWED_TRANSITIONS.get(current, frozenset()):
        raise InvalidStateTransition(
            f"cannot move invoice request from {current} to {target}",
            request_no=request.request_no,
            current=current,
            target=target,
        )
    request.status = target
    request.updated_at = utcnow()
    _record(session, request, f"transition:{target}", current, target, actor, note)


@dataclass(frozen=True)
class LineDraft:
    category: str
    item_name: str
    tax_code: str
    tax_rate_bp: int
    amount_cents: int
    tax_amount_cents: int


def resolve_timing_mode(session: Session, org_id: uuid.UUID) -> str:
    """Org-level configuration wins; the environment is the process default."""

    row = session.scalar(
        select(InvoiceAdapterSettings).where(
            InvoiceAdapterSettings.org_id == org_id,
            InvoiceAdapterSettings.deleted_at.is_(None),
        )
    )
    if row is not None:
        return row.timing_mode
    return get_settings().timing_mode


def _mapping_for(session: Session, org_id: uuid.UUID, category: str) -> InvoiceItemMapping:
    mapping = session.scalar(
        select(InvoiceItemMapping).where(
            InvoiceItemMapping.org_id == org_id,
            InvoiceItemMapping.category == category,
            InvoiceItemMapping.deleted_at.is_(None),
        )
    )
    if mapping is None:
        raise ValidationFailed(
            f"no invoice item mapping configured for category {category}", category=category
        )
    return mapping


def _locked_installments(session: Session, org_id: uuid.UUID, ids: list[uuid.UUID]) -> list[Installment]:
    """Load the selected instalments with a row lock, in the caller's order."""

    rows = session.scalars(
        select(Installment)
        .where(
            Installment.org_id == org_id,
            Installment.id.in_(ids),
            Installment.deleted_at.is_(None),
        )
        .with_for_update()
    ).all()
    by_id = {row.id: row for row in rows}
    missing = [str(i) for i in ids if i not in by_id]
    if missing:
        raise NotFound("installment not found in this organisation", installment_ids=missing)
    return [by_id[i] for i in ids]


def validate_selection(
    session: Session,
    actor: Actor,
    installments: list[Installment],
    timing_mode: str,
) -> None:
    """Apply every selection rule; order matters for a predictable error code.

    1. one and the same company (rule: 同一企业)
    2. no deposit line (422) — deposits are refundable, never taxable revenue
    3. no instalment already invoicing/invoiced (409)
    4. payment_first requires every selected instalment settled (422)
    """

    if not installments:
        raise ValidationFailed("at least one installment must be selected")

    companies = {row.company_id for row in installments}
    if len(companies) > 1:
        raise ValidationFailed(
            "all selected installments must belong to the same company",
            company_ids=sorted(str(c) for c in companies),
        )

    for row in installments:
        if row.category == InstallmentCategory.DEPOSIT.value:
            raise DepositNotInvoiceable(
                "a deposit installment cannot be invoiced",
                installment_id=str(row.id),
                period_no=row.period_no,
            )

    for row in installments:
        if row.invoice_status in {
            InstallmentInvoiceStatus.INVOICING.value,
            InstallmentInvoiceStatus.INVOICED.value,
        }:
            raise Conflict(
                "installment is already invoicing or invoiced",
                installment_id=str(row.id),
                invoice_status=row.invoice_status,
            )

    if timing_mode == "payment_first":
        unsettled = [row for row in installments if row.settlement_status != SettlementStatus.SETTLED.value]
        if unsettled:
            raise PaymentNotSettled(
                "payment-first mode only allows settled installments",
                installment_ids=[str(r.id) for r in unsettled],
                timing_mode=timing_mode,
            )
    elif timing_mode != "invoice_first":
        raise TimingModeMismatch(f"unsupported timing mode: {timing_mode}", timing_mode=timing_mode)


def build_lines(session: Session, org_id: uuid.UUID, installments: list[Installment]) -> list[LineDraft]:
    """One invoice line per selected instalment, shaped by the mapping table."""

    drafts: list[LineDraft] = []
    for row in installments:
        mapping = _mapping_for(session, org_id, row.category)
        if not mapping.invoiceable or mapping.category == InstallmentCategory.DEPOSIT.value:
            raise DepositNotInvoiceable(
                "mapping marks this category as not invoiceable", category=mapping.category
            )
        tax = tax_from_inclusive(row.amount_cents, mapping.tax_rate_bp)
        drafts.append(
            LineDraft(
                category=row.category,
                item_name=mapping.item_name,
                tax_code=mapping.tax_code,
                tax_rate_bp=mapping.tax_rate_bp,
                amount_cents=row.amount_cents,
                tax_amount_cents=tax,
            )
        )
    return drafts


@dataclass(frozen=True)
class CreateCommand:
    installment_ids: list[uuid.UUID]
    invoice_type: str
    billing_profile_id: uuid.UUID | None
    buyer_title: str | None
    buyer_tax_no: str | None
    buyer_address: str | None
    buyer_phone: str | None
    buyer_bank_name: str | None
    buyer_bank_account: str | None
    remark: str | None
    submit: bool
    timing_mode: str | None = None


BILLING_HEADER_FIELDS = ("buyer_title", "buyer_tax_no")


def _resolve_billing(
    session: Session, actor: Actor, command: CreateCommand
) -> tuple[BillingProfile | None, dict[str, str | None]]:
    """Merge an optional saved profile with inline values.

    A missing title or tax number blocks submission (422) but is tolerated while
    the request is still a draft, so a consultant can save a half-filled form.
    """

    profile: BillingProfile | None = None
    if command.billing_profile_id is not None:
        profile = session.scalar(
            select(BillingProfile).where(
                BillingProfile.org_id == actor.org_id,
                BillingProfile.id == command.billing_profile_id,
                BillingProfile.deleted_at.is_(None),
            )
        )
        if profile is None:
            raise NotFound("billing profile not found in this organisation")

    merged: dict[str, str | None] = {
        "buyer_title": command.buyer_title or (profile.title if profile else None),
        "buyer_tax_no": command.buyer_tax_no or (profile.tax_no if profile else None),
        "buyer_address": command.buyer_address or (profile.address if profile else None),
        "buyer_phone": command.buyer_phone or (profile.phone if profile else None),
        "buyer_bank_name": command.buyer_bank_name or (profile.bank_name if profile else None),
        "buyer_bank_account": command.buyer_bank_account or (profile.bank_account if profile else None),
    }

    if command.submit:
        missing = [f for f in BILLING_HEADER_FIELDS if not (merged.get(f) or "").strip()]
        if missing:
            raise BillingProfileIncomplete(
                "invoicing header is incomplete; title and tax number are required",
                missing_fields=missing,
            )
    return profile, merged


def create_request(session: Session, actor: Actor, command: CreateCommand) -> InvoiceRequest:
    """Create (and optionally submit) an invoice request."""

    require_creator(actor)

    installments = _locked_installments(session, actor.org_id, command.installment_ids)
    timing_mode = command.timing_mode or resolve_timing_mode(session, actor.org_id)
    validate_selection(session, actor, installments, timing_mode)
    profile, header = _resolve_billing(session, actor, command)
    lines = build_lines(session, actor.org_id, installments)

    company_id = installments[0].company_id
    request = InvoiceRequest(
        org_id=actor.org_id,
        site_id=actor.site_id,
        company_id=company_id,
        request_no=next_request_no(session, actor.org_id),
        status=RequestStatus.DRAFT.value,
        timing_mode=timing_mode,
        invoice_type=command.invoice_type,
        currency=installments[0].currency or get_settings().currency,
        amount_total_cents=sum(line.amount_cents for line in lines),
        tax_total_cents=sum(line.tax_amount_cents for line in lines),
        buyer_title=header["buyer_title"] or "",
        buyer_tax_no=header["buyer_tax_no"] or "",
        buyer_address=header["buyer_address"],
        buyer_phone=header["buyer_phone"],
        buyer_bank_name=header["buyer_bank_name"],
        buyer_bank_account=header["buyer_bank_account"],
        billing_profile_id=profile.id if profile else None,
        remark=command.remark,
        created_by=actor.actor_id,
        created_by_role=actor.role,
    )
    session.add(request)
    session.flush()

    for sequence, (row, line) in enumerate(zip(installments, lines, strict=True), start=1):
        # Claim the instalment itself as well as the join row: the claim is what
        # later applications check, and the partial unique index backs it up.
        row.invoice_status = InstallmentInvoiceStatus.INVOICING.value
        row.updated_at = utcnow()
        session.add(
            InvoiceRequestInstallment(
                org_id=actor.org_id,
                site_id=actor.site_id,
                request_id=request.id,
                installment_id=row.id,
                sequence=sequence,
                amount_cents=row.amount_cents,
                invoice_status=InstallmentInvoiceStatus.INVOICING.value,
                created_by=actor.actor_id,
            )
        )
        session.add(
            InvoiceRequestItem(
                org_id=actor.org_id,
                site_id=actor.site_id,
                request_id=request.id,
                sequence=sequence,
                category=line.category,
                item_name=line.item_name,
                tax_code=line.tax_code,
                tax_rate_bp=line.tax_rate_bp,
                amount_cents=line.amount_cents,
                tax_amount_cents=line.tax_amount_cents,
                created_by=actor.actor_id,
            )
        )

    _record(session, request, "created", None, RequestStatus.DRAFT.value, actor)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise Conflict("one of the selected installments is already claimed", reason=str(exc.orig)) from exc

    if command.submit:
        submit_request(session, actor, request)
    session.commit()
    session.refresh(request)
    return request


def submit_request(session: Session, actor: Actor, request: InvoiceRequest) -> InvoiceRequest:
    """draft -> pending_review after re-checking every rule at submit time."""

    if request.status != RequestStatus.DRAFT.value:
        raise InvalidStateTransition(
            "only a draft can be submitted", current=request.status, request_no=request.request_no
        )
    if not (request.buyer_title or "").strip() or not (request.buyer_tax_no or "").strip():
        raise BillingProfileIncomplete(
            "invoicing header is incomplete; title and tax number are required",
            missing_fields=[f for f in BILLING_HEADER_FIELDS if not (getattr(request, f) or "").strip()],
        )

    ids = [link.installment_id for link in request.installments]
    installments = _locked_installments(session, request.org_id, ids)
    # The request itself already holds the claim, so only re-validate the rules
    # that can change while a draft sits open (settlement, category, mapping).
    for row in installments:
        if row.category == InstallmentCategory.DEPOSIT.value:
            raise DepositNotInvoiceable("a deposit installment cannot be invoiced", installment_id=str(row.id))
    if request.timing_mode == "payment_first":
        unsettled = [r for r in installments if r.settlement_status != SettlementStatus.SETTLED.value]
        if unsettled:
            raise PaymentNotSettled(
                "payment-first mode only allows settled installments",
                installment_ids=[str(r.id) for r in unsettled],
            )

    _transition(session, request, RequestStatus.PENDING_REVIEW.value, actor)
    request.submitted_at = utcnow()
    session.commit()
    session.refresh(request)
    return request


def review_request(
    session: Session, actor: Actor, request_id: uuid.UUID, *, approve: bool, reason: str | None = None
) -> InvoiceRequest:
    """Finance-only review. Approval issues the document; rejection releases claims."""

    require_finance(actor)
    request = load_request(session, actor.org_id, request_id)
    if request.status != RequestStatus.PENDING_REVIEW.value:
        raise InvalidStateTransition(
            "only a request in pending_review can be reviewed",
            current=request.status,
            request_no=request.request_no,
        )

    if not approve:
        request.rejected_by = actor.actor_id
        request.rejected_at = utcnow()
        request.reject_reason = reason or "rejected by finance"
        _transition(session, request, RequestStatus.REJECTED.value, actor, note=request.reject_reason)
        _release_claims(session, request, actor)
        session.commit()
        session.refresh(request)
        return request

    request.approved_by = actor.actor_id
    request.approved_at = utcnow()
    _transition(session, request, RequestStatus.APPROVED.value, actor)
    session.flush()
    issue_request(session, actor, request)
    session.commit()
    session.refresh(request)
    return request


def _release_claims(session: Session, request: InvoiceRequest, actor: Actor | None) -> None:
    """Give the instalments back when a request dies before issuance."""

    for link in request.installments:
        if link.invoice_status == InstallmentInvoiceStatus.INVOICING.value:
            link.invoice_status = InstallmentInvoiceStatus.CANCELED.value
            link.updated_at = utcnow()
            installment = session.get(Installment, link.installment_id)
            if installment is not None and installment.invoice_status == InstallmentInvoiceStatus.INVOICING.value:
                installment.invoice_status = InstallmentInvoiceStatus.NOT_INVOICED.value
                installment.updated_at = utcnow()


def _adapter_settings(session: Session, org_id: uuid.UUID) -> InvoiceAdapterSettings | None:
    return session.scalar(
        select(InvoiceAdapterSettings).where(
            InvoiceAdapterSettings.org_id == org_id,
            InvoiceAdapterSettings.deleted_at.is_(None),
        )
    )


def _command_for(session: Session, request: InvoiceRequest) -> IssueCommand:
    items = sorted(request.items, key=lambda i: i.sequence)
    lines = tuple(
        AdapterLine(
            name=item.item_name,
            tax_code=item.tax_code,
            tax_rate_bp=item.tax_rate_bp,
            amount_cents=item.amount_cents,
            tax_amount_cents=item.tax_amount_cents,
        )
        for item in items
    )
    return IssueCommand(
        request_no=request.request_no,
        invoice_type=request.invoice_type,
        currency=request.currency,
        buyer_title=request.buyer_title,
        buyer_tax_no=request.buyer_tax_no,
        buyer_address=request.buyer_address,
        buyer_phone=request.buyer_phone,
        buyer_bank_name=request.buyer_bank_name,
        buyer_bank_account=request.buyer_bank_account,
        amount_total_cents=request.amount_total_cents,
        tax_total_cents=request.tax_total_cents,
        remark=request.remark,
        lines=lines,
    )


def _consume_scripted_failure(session: Session, org_id: uuid.UUID) -> str | None:
    """Take one scripted adapter failure if the org has any queued.

    The counter lives in the settings row and is decremented under the row lock,
    so a burst of retries cannot all skip the failure path.
    """

    row = session.scalar(
        select(InvoiceAdapterSettings)
        .where(
            InvoiceAdapterSettings.org_id == org_id,
            InvoiceAdapterSettings.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if row is None or row.fail_next_count <= 0:
        return None
    row.fail_next_count -= 1
    return row.fail_code or "ADAPTER_REFUSED"


def issue_request(session: Session, actor: Actor | None, request: InvoiceRequest) -> InvoiceRequest:
    """approved|failed -> issuing -> issued (sync) or stay issuing (async)."""

    settings_row = _adapter_settings(session, request.org_id)
    adapter_name = (settings_row.adapter_name if settings_row else None) or get_settings().adapter_name
    adapter = get_adapter(adapter_name)

    _transition(session, request, RequestStatus.ISSUING.value, actor)
    request.adapter_name = adapter.name
    session.flush()

    fail_code = _consume_scripted_failure(session, request.org_id)
    try:
        result = adapter.issue(_command_for(session, request), fail_code=fail_code)
    except AdapterFailure as exc:
        request.last_error_code = exc.code
        request.last_error_message = exc.message
        request.retry_count += 1
        _transition(session, request, RequestStatus.FAILED.value, actor, note=exc.code)
        return request

    request.adapter_request_id = result.adapter_request_id
    request.adapter_status = result.status
    request.last_error_code = None
    request.last_error_message = None

    if result.status == "issued" and result.invoice_no:
        _mark_issued(session, actor, request, result.invoice_no)
    return request


def _mark_issued(session: Session, actor: Actor | None, request: InvoiceRequest, invoice_no: str) -> None:
    """Write the document number back onto the request and every instalment."""

    request.invoice_no = invoice_no
    request.issued_at = utcnow()
    if request.status != RequestStatus.ISSUED.value:
        _transition(session, request, RequestStatus.ISSUED.value, actor, note=invoice_no)
    for link in request.installments:
        link.invoice_status = InstallmentInvoiceStatus.INVOICED.value
        link.updated_at = utcnow()
        installment = session.get(Installment, link.installment_id)
        if installment is not None:
            installment.invoice_status = InstallmentInvoiceStatus.INVOICED.value
            installment.updated_at = utcnow()


def retry_request(session: Session, actor: Actor, request_id: uuid.UUID) -> InvoiceRequest:
    """failed -> issuing again, reusing the same request_no."""

    require_finance(actor)
    request = load_request(session, actor.org_id, request_id)
    if request.status != RequestStatus.FAILED.value:
        raise InvalidStateTransition(
            "only a failed request can be retried", current=request.status, request_no=request.request_no
        )
    _record(session, request, "retry", request.status, RequestStatus.ISSUING.value, actor)
    issue_request(session, actor, request)
    session.commit()
    session.refresh(request)
    return request


def apply_callback(
    session: Session,
    request_no: str,
    *,
    status: str,
    invoice_no: str | None,
    org_id: uuid.UUID,
    message: str | None = None,
) -> InvoiceRequest:
    """Adapter callback: issuing -> issued, or issuing -> failed for a retry."""

    request = session.scalar(
        select(InvoiceRequest).where(
            InvoiceRequest.org_id == org_id,
            InvoiceRequest.request_no == request_no,
            InvoiceRequest.deleted_at.is_(None),
        )
    )
    if request is None:
        raise NotFound("invoice request not found", request_no=request_no)

    if request.status == RequestStatus.ISSUED.value:
        return request  # duplicate callback, already settled
    if request.status != RequestStatus.ISSUING.value:
        raise InvalidStateTransition(
            "callback only applies to a request that is issuing",
            current=request.status,
            request_no=request_no,
        )

    if status == "issued":
        if not invoice_no:
            raise ValidationFailed("invoice_no is required for an issued callback")
        request.adapter_status = "issued"
        _mark_issued(session, None, request, invoice_no)
    elif status == "failed":
        request.adapter_status = "failed"
        request.last_error_code = "ADAPTER_CALLBACK_FAILED"
        request.last_error_message = message or "adapter reported a failure"
        request.retry_count += 1
        _transition(session, request, RequestStatus.FAILED.value, None, note=message)
    else:
        raise ValidationFailed(f"unsupported callback status: {status}", status=status)

    session.commit()
    session.refresh(request)
    return request


def load_request(session: Session, org_id: uuid.UUID, request_id: uuid.UUID) -> InvoiceRequest:
    request = session.scalar(
        select(InvoiceRequest)
        .where(
            InvoiceRequest.org_id == org_id,
            InvoiceRequest.id == request_id,
            InvoiceRequest.deleted_at.is_(None),
        )
        .options(
            selectinload(InvoiceRequest.installments),
            selectinload(InvoiceRequest.items),
        )
    )
    if request is None:
        raise NotFound("invoice request not found")
    return request


def cancel_request(session: Session, actor: Actor, request_id: uuid.UUID, reason: str | None) -> InvoiceRequest:
    """Cancel a draft or a request still awaiting review, releasing the claims."""

    request = load_request(session, actor.org_id, request_id)
    if request.status not in {RequestStatus.DRAFT.value, RequestStatus.PENDING_REVIEW.value}:
        raise InvalidStateTransition(
            "only a draft or pending-review request can be canceled",
            current=request.status,
            request_no=request.request_no,
        )
    if request.status == RequestStatus.PENDING_REVIEW.value and not actor.is_finance:
        raise Forbidden("only finance may cancel a submitted request")
    _transition(session, request, RequestStatus.CANCELED.value, actor, note=reason)
    _release_claims(session, request, actor)
    session.commit()
    session.refresh(request)
    return request


def seed_mappings(session: Session, org_id: uuid.UUID, site_id: uuid.UUID, actor_id: uuid.UUID | None = None) -> list[InvoiceItemMapping]:
    """Insert the default category -> invoice line mapping for one organisation."""

    defaults = [
        ("membership_fee", "Annual membership service fee", "3070301000000000000", 600, True),
        ("rent", "Meeting room rental", "3040301000000000000", 900, True),
        ("service_fee", "Business support service fee", "3040402000000000000", 600, True),
        ("deposit", "Refundable deposit (not invoiceable)", "0000000000000000000", 0, False),
    ]
    created: list[InvoiceItemMapping] = []
    for category, name, tax_code, rate_bp, invoiceable in defaults:
        existing = session.scalar(
            select(InvoiceItemMapping).where(
                InvoiceItemMapping.org_id == org_id, InvoiceItemMapping.category == category
            )
        )
        if existing is not None:
            created.append(existing)
            continue
        row = InvoiceItemMapping(
            org_id=org_id,
            site_id=site_id,
            category=category,
            item_name=name,
            tax_code=tax_code,
            tax_rate_bp=rate_bp,
            invoiceable=invoiceable,
            created_by=actor_id,
        )
        session.add(row)
        created.append(row)
    session.commit()
    return created
