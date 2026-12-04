"""Request/response models for the invoice-request API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


InvoiceType = Literal["vat_special", "vat_normal", "e_invoice"]
TimingMode = Literal["invoice_first", "payment_first"]


class InvoiceRequestCreate(BaseModel):
    """Body of POST /api/finance/invoice-requests."""

    model_config = ConfigDict(extra="forbid")

    installment_ids: list[uuid.UUID] = Field(min_length=1)
    invoice_type: InvoiceType = "vat_normal"
    billing_profile_id: uuid.UUID | None = None
    buyer_title: str | None = Field(default=None, max_length=200)
    buyer_tax_no: str | None = Field(default=None, max_length=32)
    buyer_address: str | None = Field(default=None, max_length=200)
    buyer_phone: str | None = Field(default=None, max_length=32)
    buyer_bank_name: str | None = Field(default=None, max_length=120)
    buyer_bank_account: str | None = Field(default=None, max_length=64)
    remark: str | None = Field(default=None, max_length=1000)
    submit: bool = Field(
        default=True,
        description="Submit for finance review immediately after the draft is written.",
    )
    timing_mode: TimingMode | None = Field(
        default=None, description="Override the org-level timing configuration."
    )


class ReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool
    reason: str | None = Field(default=None, max_length=500)


class CallbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_no: str = Field(min_length=4, max_length=40)
    status: Literal["issued", "failed"]
    invoice_no: str | None = Field(default=None, max_length=40)
    message: str | None = Field(default=None, max_length=500)


class CancelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


class InstallmentLinkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    installment_id: uuid.UUID
    sequence: int
    amount_cents: int
    invoice_status: str


class ItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sequence: int
    category: str
    item_name: str
    tax_code: str
    tax_rate_bp: int
    amount_cents: int
    tax_amount_cents: int


class InvoiceRequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    request_no: str
    org_id: uuid.UUID
    site_id: uuid.UUID
    company_id: uuid.UUID
    status: str
    timing_mode: str
    invoice_type: str
    currency: str
    amount_total_cents: int
    tax_total_cents: int
    buyer_title: str
    buyer_tax_no: str
    invoice_no: str | None
    adapter_name: str | None
    adapter_status: str | None
    last_error_code: str | None
    retry_count: int
    created_at: datetime
    submitted_at: datetime | None
    approved_at: datetime | None
    issued_at: datetime | None
    installments: list[InstallmentLinkOut] = Field(default_factory=list)
    items: list[ItemOut] = Field(default_factory=list)


class ErrorOut(BaseModel):
    code: str
    message: str
    details: dict = Field(default_factory=dict)


class MappingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    category: str
    item_name: str
    tax_code: str
    tax_rate_bp: int
    invoiceable: bool
