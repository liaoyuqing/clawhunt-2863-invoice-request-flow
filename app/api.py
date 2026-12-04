"""HTTP layer for the invoice-request flow.

Every endpoint is a thin translation of a service call: parse, authorise,
delegate, serialise. Errors are converted to a stable JSON envelope
{"code", "message", "details"} with the domain status code.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import services
from app.db import get_session_factory
from app.errors import DomainError
from app.iam import Actor, require_finance, resolve_actor
from app.models import InvoiceItemMapping, InvoiceRequest
from app.schemas import (
    CallbackBody,
    CancelBody,
    InvoiceRequestCreate,
    InvoiceRequestOut,
    MappingOut,
    ReviewBody,
)

router = APIRouter(prefix="/api/finance", tags=["finance"])

def get_session():
    """Yield a request-scoped session; the engine is built on first use."""

    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


SessionDep = Annotated[Session, Depends(get_session)]
ActorDep = Annotated[Actor, Depends(resolve_actor)]


@router.post("/invoice-requests", response_model=InvoiceRequestOut, status_code=201)
def create_invoice_request(
    body: InvoiceRequestCreate, session: SessionDep, actor: ActorDep
) -> InvoiceRequestOut:
    """Create an invoice application for one or more instalments.

    Submits to pending_review in the same call unless submit=false.
    """

    command = services.CreateCommand(
        installment_ids=list(body.installment_ids),
        invoice_type=body.invoice_type,
        billing_profile_id=body.billing_profile_id,
        buyer_title=body.buyer_title,
        buyer_tax_no=body.buyer_tax_no,
        buyer_address=body.buyer_address,
        buyer_phone=body.buyer_phone,
        buyer_bank_name=body.buyer_bank_name,
        buyer_bank_account=body.buyer_bank_account,
        remark=body.remark,
        submit=body.submit,
        timing_mode=body.timing_mode,
    )
    request = services.create_request(session, actor, command)
    return InvoiceRequestOut.model_validate(services.load_request(session, actor.org_id, request.id))


@router.get("/invoice-requests", response_model=list[InvoiceRequestOut])
def list_invoice_requests(
    session: SessionDep,
    actor: ActorDep,
    status: str | None = Query(default=None),
    company_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[InvoiceRequestOut]:
    """List the caller organisation's requests, newest first."""

    stmt = (
        select(InvoiceRequest)
        .where(InvoiceRequest.org_id == actor.org_id, InvoiceRequest.deleted_at.is_(None))
        .order_by(InvoiceRequest.created_at.desc())
        .limit(limit)
    )
    if status:
        stmt = stmt.where(InvoiceRequest.status == status)
    if company_id:
        stmt = stmt.where(InvoiceRequest.company_id == company_id)
    rows = session.scalars(stmt).all()
    return [
        InvoiceRequestOut.model_validate(services.load_request(session, actor.org_id, row.id))
        for row in rows
    ]


@router.get("/invoice-requests/{request_id}", response_model=InvoiceRequestOut)
def get_invoice_request(
    request_id: uuid.UUID, session: SessionDep, actor: ActorDep
) -> InvoiceRequestOut:
    return InvoiceRequestOut.model_validate(services.load_request(session, actor.org_id, request_id))


@router.post("/invoice-requests/{request_id}/submit", response_model=InvoiceRequestOut)
def submit_invoice_request(
    request_id: uuid.UUID, session: SessionDep, actor: ActorDep
) -> InvoiceRequestOut:
    """draft -> pending_review."""

    request = services.load_request(session, actor.org_id, request_id)
    services.submit_request(session, actor, request)
    return InvoiceRequestOut.model_validate(services.load_request(session, actor.org_id, request_id))


@router.post("/invoice-requests/{request_id}/review", response_model=InvoiceRequestOut)
def review_invoice_request(
    request_id: uuid.UUID, body: ReviewBody, session: SessionDep, actor: ActorDep
) -> InvoiceRequestOut:
    """Finance-only. Approving issues the document in the same transaction.

    A sales consultant calling this gets 403 before any state is read.
    """

    require_finance(actor)
    request = services.review_request(
        session, actor, request_id, approve=body.approve, reason=body.reason
    )
    return InvoiceRequestOut.model_validate(services.load_request(session, actor.org_id, request.id))


@router.post("/invoice-requests/{request_id}/retry", response_model=InvoiceRequestOut)
def retry_invoice_request(
    request_id: uuid.UUID, session: SessionDep, actor: ActorDep
) -> InvoiceRequestOut:
    """Re-drive a failed request; the request_no is reused by construction."""

    require_finance(actor)
    request = services.retry_request(session, actor, request_id)
    return InvoiceRequestOut.model_validate(services.load_request(session, actor.org_id, request.id))


@router.post("/invoice-requests/{request_id}/cancel", response_model=InvoiceRequestOut)
def cancel_invoice_request(
    request_id: uuid.UUID, body: CancelBody, session: SessionDep, actor: ActorDep
) -> InvoiceRequestOut:
    request = services.cancel_request(session, actor, request_id, body.reason)
    return InvoiceRequestOut.model_validate(services.load_request(session, actor.org_id, request.id))


@router.post("/invoice-requests/callback", response_model=InvoiceRequestOut)
def invoice_callback(body: CallbackBody, session: SessionDep, actor: ActorDep) -> InvoiceRequestOut:
    """Adapter callback (or poller result) written back onto request + instalments."""

    request = services.apply_callback(
        session,
        body.request_no,
        status=body.status,
        invoice_no=body.invoice_no,
        org_id=actor.org_id,
        message=body.message,
    )
    return InvoiceRequestOut.model_validate(services.load_request(session, actor.org_id, request.id))


@router.get("/invoice-item-mappings", response_model=list[MappingOut])
def list_mappings(session: SessionDep, actor: ActorDep) -> list[MappingOut]:
    rows = session.scalars(
        select(InvoiceItemMapping)
        .where(
            InvoiceItemMapping.org_id == actor.org_id,
            InvoiceItemMapping.deleted_at.is_(None),
        )
        .order_by(InvoiceItemMapping.category)
    ).all()
    return [MappingOut.model_validate(row) for row in rows]


def domain_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Render a DomainError with its status code and machine-readable body."""

    assert isinstance(exc, DomainError)
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "code": exc.code,
            "message": exc.message,
            "details": exc.details,
        },
    )
