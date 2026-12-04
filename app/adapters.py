"""Invoice issuance adapter layer.

The tax gateway is not part of this work order, so two local adapters stand in
for it. Both implement the same `InvoiceAdapter` protocol, and the service
layer only ever talks to that protocol; replacing them with an HTTP client is
a single-class change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from app.errors import AdapterFailure, ValidationFailed


@dataclass(frozen=True)
class AdapterLine:
    name: str
    tax_code: str
    tax_rate_bp: int
    amount_cents: int
    tax_amount_cents: int


@dataclass(frozen=True)
class IssueCommand:
    """Everything an adapter needs to emit one invoice document."""

    request_no: str
    invoice_type: str
    currency: str
    buyer_title: str
    buyer_tax_no: str
    buyer_address: str | None
    buyer_phone: str | None
    buyer_bank_name: str | None
    buyer_bank_account: str | None
    amount_total_cents: int
    tax_total_cents: int
    remark: str | None
    lines: tuple[AdapterLine, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class IssueResult:
    """Adapter outcome: issued means a document number came back."""

    status: str
    invoice_no: str | None
    adapter_request_id: str
    message: str | None = None


class InvoiceAdapter:
    name = "base"

    def issue(self, command: IssueCommand, *, fail_code: str | None = None) -> IssueResult:
        raise NotImplementedError


class LocalSyncAdapter(InvoiceAdapter):
    """Issues synchronously and returns a deterministic document number."""

    name = "local_sync"

    def issue(self, command: IssueCommand, *, fail_code: str | None = None) -> IssueResult:
        if fail_code:
            raise AdapterFailure(fail_code, "scripted adapter refusal")
        invoice_no = "FP" + command.request_no.replace("-", "")
        return IssueResult(
            status="issued",
            invoice_no=invoice_no,
            adapter_request_id="sync-" + command.request_no,
        )


class LocalAsyncAdapter(InvoiceAdapter):
    """Accepts the document and answers later through the callback endpoint."""

    name = "local_async"

    def issue(self, command: IssueCommand, *, fail_code: str | None = None) -> IssueResult:
        if fail_code:
            raise AdapterFailure(fail_code, "scripted adapter refusal")
        return IssueResult(
            status="accepted",
            invoice_no=None,
            adapter_request_id="async-" + command.request_no,
        )


_ADAPTERS: dict[str, InvoiceAdapter] = {
    LocalSyncAdapter.name: LocalSyncAdapter(),
    LocalAsyncAdapter.name: LocalAsyncAdapter(),
}


def get_adapter(name: str) -> InvoiceAdapter:
    adapter = _ADAPTERS.get(name)
    if adapter is None:
        raise ValidationFailed(f"unknown adapter: {name}", adapter=name)
    return adapter


def tax_from_inclusive(amount_cents: int, tax_rate_bp: int) -> int:
    """Split tax out of a tax-inclusive amount, in cents, half-up.

    Quoted membership prices already contain tax, so the line tax is
    amount * rate / (10000 + rate); the remainder is the tax-exclusive base.
    """

    if tax_rate_bp <= 0:
        return 0
    rate = Decimal(tax_rate_bp)
    raw = Decimal(amount_cents) * rate / (Decimal(10000) + rate)
    return int(raw.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def tax_exclusive_base(amount_cents: int, tax_cents: int) -> int:
    return amount_cents - tax_cents
