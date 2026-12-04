"""SQLAlchemy 2.0 ORM models for the invoice-request flow.

Every business table carries the platform-wide columns required by the
programme convention: id (UUID), org_id, site_id, created_at, created_by,
updated_at, deleted_at (soft delete). Money is stored as integer cents.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Everything lives in one dedicated schema so the delivery never collides with
# other objects in a shared test database.
SCHEMA = "fin2863"


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA)


class TimeStamped:
    """Column bundle shared by every business table."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Installment(Base, TimeStamped):
    """One scheduled payment instalment of a membership contract."""

    __tablename__ = "installments"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    company_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    contract_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    period_no: Mapped[int] = mapped_column(Integer, nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default=text("'CNY'"))
    due_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    settlement_status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'unsettled'")
    )
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    invoice_status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'not_invoiced'")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("org_id", "contract_id", "period_no", name="uq_installments_contract_period"),
        CheckConstraint(
            "category in ('membership_fee','rent','service_fee','deposit')",
            name="ck_installments_category",
        ),
        CheckConstraint(
            "settlement_status in ('unsettled','settled')", name="ck_installments_settlement"
        ),
        CheckConstraint(
            "invoice_status in ('not_invoiced','invoicing','invoiced')",
            name="ck_installments_invoice_status",
        ),
        CheckConstraint("amount_cents >= 0", name="ck_installments_amount_non_negative"),
        Index("ix_installments_org_id", "org_id"),
        Index("ix_installments_site_id", "site_id"),
        Index("ix_installments_company_id", "company_id"),
        Index("ix_installments_contract_id", "contract_id"),
        Index("ix_installments_org_company", "org_id", "company_id"),
        Index("ix_installments_org_invoice_status", "org_id", "invoice_status"),
    )


class BillingProfile(Base, TimeStamped):
    """Saved invoicing header (title, tax number, address, bank) of a company."""

    __tablename__ = "billing_profiles"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    company_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    tax_no: Mapped[str] = mapped_column(String(32), nullable=False)
    address: Mapped[str | None] = mapped_column(String(200), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    bank_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    bank_account: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    __table_args__ = (
        Index("ix_billing_profiles_org_id", "org_id"),
        Index("ix_billing_profiles_site_id", "site_id"),
        Index("ix_billing_profiles_company_id", "company_id"),
        Index("ix_billing_profiles_org_company", "org_id", "company_id"),
        Index(
            "uq_billing_profiles_default",
            "org_id",
            "company_id",
            unique=True,
            postgresql_where=text("is_default and deleted_at is null"),
        ),
    )


class InvoiceItemMapping(Base, TimeStamped):
    """Maps an instalment category to an invoice line (name, tax code, tax rate)."""

    __tablename__ = "invoice_item_mappings"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    item_name: Mapped[str] = mapped_column(String(120), nullable=False)
    tax_code: Mapped[str] = mapped_column(String(32), nullable=False)
    tax_rate_bp: Mapped[int] = mapped_column(Integer, nullable=False)
    invoiceable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("org_id", "category", name="uq_invoice_item_mappings_org_category"),
        CheckConstraint("tax_rate_bp >= 0 and tax_rate_bp <= 10000", name="ck_item_mapping_rate"),
        Index("ix_invoice_item_mappings_org_id", "org_id"),
        Index("ix_invoice_item_mappings_site_id", "site_id"),
    )


class InvoiceRequest(Base, TimeStamped):
    """An invoice application: draft -> pending_review -> approved -> issuing -> issued/failed."""

    __tablename__ = "invoice_requests"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    company_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    request_no: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'draft'"))
    timing_mode: Mapped[str] = mapped_column(String(20), nullable=False)
    invoice_type: Mapped[str] = mapped_column(String(20), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default=text("'CNY'"))
    amount_total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    tax_total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    buyer_title: Mapped[str] = mapped_column(String(200), nullable=False)
    buyer_tax_no: Mapped[str] = mapped_column(String(32), nullable=False)
    buyer_address: Mapped[str | None] = mapped_column(String(200), nullable=True)
    buyer_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    buyer_bank_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    buyer_bank_account: Mapped[str | None] = mapped_column(String(64), nullable=True)
    billing_profile_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    adapter_name: Mapped[str | None] = mapped_column(String(60), nullable=True)
    adapter_request_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    adapter_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    invoice_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    created_by_role: Mapped[str | None] = mapped_column(String(24), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    installments: Mapped[list["InvoiceRequestInstallment"]] = relationship(
        back_populates="request", cascade="all, delete-orphan", order_by="InvoiceRequestInstallment.sequence"
    )
    items: Mapped[list["InvoiceRequestItem"]] = relationship(
        back_populates="request", cascade="all, delete-orphan", order_by="InvoiceRequestItem.sequence"
    )

    __table_args__ = (
        UniqueConstraint("org_id", "request_no", name="uq_invoice_requests_org_request_no"),
        CheckConstraint(
            "status in ('draft','pending_review','approved','issuing','issued','failed','rejected','canceled')",
            name="ck_invoice_requests_status",
        ),
        CheckConstraint("timing_mode in ('invoice_first','payment_first')", name="ck_invoice_requests_timing"),
        CheckConstraint(
            "invoice_type in ('vat_special','vat_normal','e_invoice')", name="ck_invoice_requests_type"
        ),
        CheckConstraint("amount_total_cents >= 0", name="ck_invoice_requests_amount"),
        Index("ix_invoice_requests_org_id", "org_id"),
        Index("ix_invoice_requests_site_id", "site_id"),
        Index("ix_invoice_requests_company_id", "company_id"),
        Index("ix_invoice_requests_org_status", "org_id", "status"),
        Index("ix_invoice_requests_org_company", "org_id", "company_id"),
    )


class InvoiceRequestInstallment(Base, TimeStamped):
    """Join row: which instalments this request covers and their own invoice status."""

    __tablename__ = "invoice_request_installments"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    request_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("invoice_requests.id", ondelete="CASCADE"), nullable=False
    )
    installment_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("installments.id", ondelete="RESTRICT"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    invoice_status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'invoicing'")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    request: Mapped[InvoiceRequest] = relationship(back_populates="installments")

    __table_args__ = (
        UniqueConstraint("request_id", "installment_id", name="uq_iri_request_installment"),
        # At most one live claim per instalment, enforced by the database so two
        # concurrent applications cannot both reserve the same instalment.
        Index(
            "uq_iri_active_installment",
            "installment_id",
            unique=True,
            postgresql_where=text("invoice_status in ('invoicing','invoiced')"),
        ),
        Index("ix_iri_request", "request_id"),
        Index("ix_iri_installment", "installment_id"),
        Index("ix_iri_org_id", "org_id"),
        Index("ix_iri_site_id", "site_id"),
        CheckConstraint(
            "invoice_status in ('invoicing','invoiced','canceled')", name="ck_iri_invoice_status"
        ),
    )


class InvoiceRequestItem(Base, TimeStamped):
    """Snapshot of the invoice detail lines built from invoice_item_mappings."""

    __tablename__ = "invoice_request_items"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    request_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("invoice_requests.id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    item_name: Mapped[str] = mapped_column(String(120), nullable=False)
    tax_code: Mapped[str] = mapped_column(String(32), nullable=False)
    tax_rate_bp: Mapped[int] = mapped_column(Integer, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tax_amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    request: Mapped[InvoiceRequest] = relationship(back_populates="items")

    __table_args__ = (
        UniqueConstraint("request_id", "sequence", name="uq_iri_items_request_sequence"),
        Index("ix_iri_items_request", "request_id"),
        Index("ix_iri_items_org_id", "org_id"),
        Index("ix_iri_items_site_id", "site_id"),
    )


class InvoiceRequestEvent(Base, TimeStamped):
    """Append-only status trail for one invoice request (audit)."""

    __tablename__ = "invoice_request_events"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    request_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("invoice_requests.id", ondelete="CASCADE"), nullable=False
    )
    event: Mapped[str] = mapped_column(String(40), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    actor_role: Mapped[str | None] = mapped_column(String(24), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    __table_args__ = (
        Index("ix_invoice_request_events_request", "request_id"),
        Index("ix_ire_org_id", "org_id"),
        Index("ix_ire_site_id", "site_id"),
    )

class InvoiceAdapterSettings(Base, TimeStamped):
    """Per-org adapter configuration and a small scripted-failure switch.

    The scripted failure exists so the retry path can be demonstrated without
    touching a real tax gateway: consumption is atomic and one row per org.
    """

    __tablename__ = "invoice_adapter_settings"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    timing_mode: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'invoice_first'"))
    adapter_name: Mapped[str] = mapped_column(String(60), nullable=False, server_default=text("'local_sync'"))
    adapter_mode: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'sync'"))
    fail_next_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    fail_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    __table_args__ = (
        CheckConstraint("timing_mode in ('invoice_first','payment_first')", name="ck_ads_timing"),
        CheckConstraint("adapter_mode in ('sync','async')", name="ck_ads_mode"),
        CheckConstraint("fail_next_count >= 0", name="ck_ads_fail_count"),
        UniqueConstraint("org_id", name="uq_ads_org"),
    )
