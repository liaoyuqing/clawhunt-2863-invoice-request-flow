"""invoice request flow baseline

Revision ID: 0001_invoice_flow
Revises:
Create Date: 2026-12-04

Creates the whole finance-invoice domain in its own schema. Hand-written on
purpose: autogenerate runs against a shared test database that holds many
unrelated schemas, and a hand-written migration keeps upgrade and downgrade
symmetric.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_invoice_flow"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = "fin2863"

# Shared column bundle required by the programme convention.
BASE_COLUMNS = (
    "id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at",
)


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    op.execute(f"create schema if not exists {SCHEMA}")

    op.create_table(
        "installments",
        *_base_columns(),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("contract_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_no", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default=sa.text("'CNY'"), nullable=False),
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("settlement_status", sa.String(length=16), server_default=sa.text("'unsettled'"), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invoice_status", sa.String(length=16), server_default=sa.text("'not_invoiced'"), nullable=False),
        sa.UniqueConstraint("org_id", "contract_id", "period_no", name="uq_installments_contract_period"),
        sa.CheckConstraint(
            "category in ('membership_fee','rent','service_fee','deposit')", name="ck_installments_category"
        ),
        sa.CheckConstraint("settlement_status in ('unsettled','settled')", name="ck_installments_settlement"),
        sa.CheckConstraint(
            "invoice_status in ('not_invoiced','invoicing','invoiced')", name="ck_installments_invoice_status"
        ),
        sa.CheckConstraint("amount_cents >= 0", name="ck_installments_amount_non_negative"),
        schema=SCHEMA,
    )
    op.create_index("ix_installments_org_id", "installments", ["org_id"], schema=SCHEMA)
    op.create_index("ix_installments_site_id", "installments", ["site_id"], schema=SCHEMA)
    op.create_index("ix_installments_company_id", "installments", ["company_id"], schema=SCHEMA)
    op.create_index("ix_installments_contract_id", "installments", ["contract_id"], schema=SCHEMA)
    op.create_index("ix_installments_org_company", "installments", ["org_id", "company_id"], schema=SCHEMA)
    op.create_index(
        "ix_installments_org_invoice_status", "installments", ["org_id", "invoice_status"], schema=SCHEMA
    )

    op.create_table(
        "billing_profiles",
        *_base_columns(),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("tax_no", sa.String(length=32), nullable=False),
        sa.Column("address", sa.String(length=200), nullable=True),
        sa.Column("phone", sa.String(length=32), nullable=True),
        sa.Column("bank_name", sa.String(length=120), nullable=True),
        sa.Column("bank_account", sa.String(length=64), nullable=True),
        sa.Column("is_default", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        schema=SCHEMA,
    )
    op.create_index("ix_billing_profiles_org_id", "billing_profiles", ["org_id"], schema=SCHEMA)
    op.create_index("ix_billing_profiles_site_id", "billing_profiles", ["site_id"], schema=SCHEMA)
    op.create_index("ix_billing_profiles_company_id", "billing_profiles", ["company_id"], schema=SCHEMA)
    op.create_index("ix_billing_profiles_org_company", "billing_profiles", ["org_id", "company_id"], schema=SCHEMA)
    op.create_index(
        "uq_billing_profiles_default",
        "billing_profiles",
        ["org_id", "company_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("is_default and deleted_at is null"),
    )

    op.create_table(
        "invoice_item_mappings",
        *_base_columns(),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("item_name", sa.String(length=120), nullable=False),
        sa.Column("tax_code", sa.String(length=32), nullable=False),
        sa.Column("tax_rate_bp", sa.Integer(), nullable=False),
        sa.Column("invoiceable", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.UniqueConstraint("org_id", "category", name="uq_invoice_item_mappings_org_category"),
        sa.CheckConstraint("tax_rate_bp >= 0 and tax_rate_bp <= 10000", name="ck_item_mapping_rate"),
        schema=SCHEMA,
    )
    op.create_index("ix_invoice_item_mappings_org_id", "invoice_item_mappings", ["org_id"], schema=SCHEMA)
    op.create_index("ix_invoice_item_mappings_site_id", "invoice_item_mappings", ["site_id"], schema=SCHEMA)

    op.create_table(
        "invoice_requests",
        *_base_columns(),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_no", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("timing_mode", sa.String(length=20), nullable=False),
        sa.Column("invoice_type", sa.String(length=20), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default=sa.text("'CNY'"), nullable=False),
        sa.Column("amount_total_cents", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("tax_total_cents", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("buyer_title", sa.String(length=200), nullable=False),
        sa.Column("buyer_tax_no", sa.String(length=32), nullable=False),
        sa.Column("buyer_address", sa.String(length=200), nullable=True),
        sa.Column("buyer_phone", sa.String(length=32), nullable=True),
        sa.Column("buyer_bank_name", sa.String(length=120), nullable=True),
        sa.Column("buyer_bank_account", sa.String(length=64), nullable=True),
        sa.Column("billing_profile_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column("adapter_name", sa.String(length=60), nullable=True),
        sa.Column("adapter_request_id", sa.String(length=80), nullable=True),
        sa.Column("adapter_status", sa.String(length=24), nullable=True),
        sa.Column("invoice_no", sa.String(length=40), nullable=True),
        sa.Column("last_error_code", sa.String(length=60), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_by_role", sa.String(length=24), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reject_reason", sa.Text(), nullable=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("org_id", "request_no", name="uq_invoice_requests_org_request_no"),
        sa.CheckConstraint(
            "status in ('draft','pending_review','approved','issuing','issued','failed','rejected','canceled')",
            name="ck_invoice_requests_status",
        ),
        sa.CheckConstraint("timing_mode in ('invoice_first','payment_first')", name="ck_invoice_requests_timing"),
        sa.CheckConstraint(
            "invoice_type in ('vat_special','vat_normal','e_invoice')", name="ck_invoice_requests_type"
        ),
        sa.CheckConstraint("amount_total_cents >= 0", name="ck_invoice_requests_amount"),
        schema=SCHEMA,
    )
    op.create_index("ix_invoice_requests_org_id", "invoice_requests", ["org_id"], schema=SCHEMA)
    op.create_index("ix_invoice_requests_site_id", "invoice_requests", ["site_id"], schema=SCHEMA)
    op.create_index("ix_invoice_requests_company_id", "invoice_requests", ["company_id"], schema=SCHEMA)
    op.create_index("ix_invoice_requests_org_status", "invoice_requests", ["org_id", "status"], schema=SCHEMA)
    op.create_index("ix_invoice_requests_org_company", "invoice_requests", ["org_id", "company_id"], schema=SCHEMA)

    op.create_table(
        "invoice_request_installments",
        *_base_columns(),
        sa.Column("request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("installment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("invoice_status", sa.String(length=16), server_default=sa.text("'invoicing'"), nullable=False),
        sa.ForeignKeyConstraint(["request_id"], [f"{SCHEMA}.invoice_requests.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["installment_id"], [f"{SCHEMA}.installments.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("request_id", "installment_id", name="uq_iri_request_installment"),
        sa.CheckConstraint("invoice_status in ('invoicing','invoiced','canceled')", name="ck_iri_invoice_status"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_iri_request", "invoice_request_installments", ["request_id"], schema=SCHEMA
    )
    op.create_index(
        "ix_iri_installment", "invoice_request_installments", ["installment_id"], schema=SCHEMA
    )
    op.create_index("ix_iri_org_id", "invoice_request_installments", ["org_id"], schema=SCHEMA)
    op.create_index("ix_iri_site_id", "invoice_request_installments", ["site_id"], schema=SCHEMA)
    op.create_index(
        "uq_iri_active_installment",
        "invoice_request_installments",
        ["installment_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("invoice_status in ('invoicing','invoiced')"),
    )

    op.create_table(
        "invoice_request_items",
        *_base_columns(),
        sa.Column("request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("item_name", sa.String(length=120), nullable=False),
        sa.Column("tax_code", sa.String(length=32), nullable=False),
        sa.Column("tax_rate_bp", sa.Integer(), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("tax_amount_cents", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["request_id"], [f"{SCHEMA}.invoice_requests.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("request_id", "sequence", name="uq_iri_items_request_sequence"),
        schema=SCHEMA,
    )
    op.create_index("ix_iri_items_request", "invoice_request_items", ["request_id"], schema=SCHEMA)
    op.create_index("ix_iri_items_org_id", "invoice_request_items", ["org_id"], schema=SCHEMA)
    op.create_index("ix_iri_items_site_id", "invoice_request_items", ["site_id"], schema=SCHEMA)

    op.create_table(
        "invoice_request_events",
        *_base_columns(),
        sa.Column("request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event", sa.String(length=40), nullable=False),
        sa.Column("from_status", sa.String(length=24), nullable=True),
        sa.Column("to_status", sa.String(length=24), nullable=True),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_role", sa.String(length=24), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["request_id"], [f"{SCHEMA}.invoice_requests.id"], ondelete="CASCADE"),
        schema=SCHEMA,
    )
    op.create_index("ix_invoice_request_events_request", "invoice_request_events", ["request_id"], schema=SCHEMA)
    op.create_index("ix_ire_org_id", "invoice_request_events", ["org_id"], schema=SCHEMA)
    op.create_index("ix_ire_site_id", "invoice_request_events", ["site_id"], schema=SCHEMA)

    op.create_table(
        "invoice_adapter_settings",
        *_base_columns(),
        sa.Column("timing_mode", sa.String(length=20), server_default=sa.text("'invoice_first'"), nullable=False),
        sa.Column("adapter_name", sa.String(length=60), server_default=sa.text("'local_sync'"), nullable=False),
        sa.Column("adapter_mode", sa.String(length=10), server_default=sa.text("'sync'"), nullable=False),
        sa.Column("fail_next_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("fail_code", sa.String(length=60), nullable=True),
        sa.UniqueConstraint("org_id", name="uq_ads_org"),
        sa.CheckConstraint("timing_mode in ('invoice_first','payment_first')", name="ck_ads_timing"),
        sa.CheckConstraint("adapter_mode in ('sync','async')", name="ck_ads_mode"),
        sa.CheckConstraint("fail_next_count >= 0", name="ck_ads_fail_count"),
        schema=SCHEMA,
    )

    # updated_at must move on plain SQL updates too, not only through the ORM.
    op.execute(
        f"""
        create or replace function {SCHEMA}.touch_updated_at() returns trigger as $$
        begin
            new.updated_at = clock_timestamp();
            return new;
        end;
        $$ language plpgsql
        """
    )
    for table in (
        "installments",
        "billing_profiles",
        "invoice_item_mappings",
        "invoice_requests",
        "invoice_request_installments",
        "invoice_request_items",
        "invoice_request_events",
        "invoice_adapter_settings",
    ):
        op.execute(
            f"create trigger trg_{table}_touch before update on {SCHEMA}.{table} "
            f"for each row execute function {SCHEMA}.touch_updated_at()"
        )


def downgrade() -> None:
    # Drop the domain tables in reverse dependency order and keep the schema
    # itself, because alembic's version table lives there too.
    for table in (
        "invoice_request_events",
        "invoice_request_items",
        "invoice_request_installments",
        "invoice_adapter_settings",
        "invoice_requests",
        "invoice_item_mappings",
        "billing_profiles",
        "installments",
    ):
        op.drop_table(table, schema=SCHEMA)
    op.execute(f"drop function if exists {SCHEMA}.touch_updated_at()")
