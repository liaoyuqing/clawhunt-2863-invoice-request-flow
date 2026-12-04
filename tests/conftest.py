"""Shared fixtures: a real PostgreSQL schema, a seeded organisation, HTTP client."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import get_engine, get_session_factory, reset_engine
from app.models import Installment, InvoiceAdapterSettings
from app.services import seed_mappings

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ALL_TABLES = (
    "invoice_request_events",
    "invoice_request_items",
    "invoice_request_installments",
    "invoice_adapter_settings",
    "invoice_requests",
    "invoice_item_mappings",
    "billing_profiles",
    "installments",
)


def _db_url() -> str:
    url = os.environ.get("FIN_DB_URL", "").strip()
    if not url:
        pytest.skip("FIN_DB_URL is not set; run the database suite with a PostgreSQL 16 URL")
    return url


@pytest.fixture(scope="session", autouse=True)
def migrated_schema() -> Iterator[None]:
    """Apply the migration once per session, then drop the cached engine."""

    _db_url()
    env = dict(os.environ)
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
        env=env,
        timeout=300,
    )
    reset_engine()
    yield
    reset_engine()


@pytest.fixture()
def session():
    """A clean session with every table emptied before the test runs."""

    factory = get_session_factory()
    s = factory()
    try:
        with get_engine().begin() as conn:
            conn.execute(text("truncate table " + ", ".join("fin2863." + t for t in ALL_TABLES) + " cascade"))
        yield s
    finally:
        s.rollback()
        s.close()


@pytest.fixture()
def org_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture()
def site_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture()
def company_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture()
def seeded(session, org_id, site_id):
    """Reference data: category mappings and the org adapter settings row."""

    seed_mappings(session, org_id, site_id)
    session.add(
        InvoiceAdapterSettings(
            org_id=org_id,
            site_id=site_id,
            timing_mode="invoice_first",
            adapter_name="local_sync",
            adapter_mode="sync",
            fail_next_count=0,
        )
    )
    session.commit()
    return True


def make_installment(
    session,
    *,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    company_id: uuid.UUID,
    contract_id: uuid.UUID,
    period_no: int,
    category: str,
    amount_cents: int,
    settlement_status: str = "unsettled",
) -> Installment:
    row = Installment(
        org_id=org_id,
        site_id=site_id,
        company_id=company_id,
        contract_id=contract_id,
        period_no=period_no,
        category=category,
        amount_cents=amount_cents,
        currency="CNY",
        due_date=datetime.now(UTC) + timedelta(days=30 * period_no),
        settlement_status=settlement_status,
        invoice_status="not_invoiced",
    )
    session.add(row)
    session.commit()
    return row


@pytest.fixture()
def installments(session, org_id, site_id, company_id):
    """Two invoiceable instalments, one deposit, one already-invoiced, one unpaid."""

    contract = uuid.uuid4()
    rows = {
        "first": make_installment(
            session, org_id=org_id, site_id=site_id, company_id=company_id, contract_id=contract,
            period_no=1, category="membership_fee", amount_cents=600000, settlement_status="settled",
        ),
        "second": make_installment(
            session, org_id=org_id, site_id=site_id, company_id=company_id, contract_id=contract,
            period_no=2, category="rent", amount_cents=300000, settlement_status="settled",
        ),
        "deposit": make_installment(
            session, org_id=org_id, site_id=site_id, company_id=company_id, contract_id=contract,
            period_no=3, category="deposit", amount_cents=200000, settlement_status="settled",
        ),
        "unpaid": make_installment(
            session, org_id=org_id, site_id=site_id, company_id=company_id, contract_id=contract,
            period_no=4, category="service_fee", amount_cents=100000, settlement_status="unsettled",
        ),
        "already": make_installment(
            session, org_id=org_id, site_id=site_id, company_id=company_id, contract_id=contract,
            period_no=5, category="membership_fee", amount_cents=150000, settlement_status="settled",
        ),
    }
    rows["already"].invoice_status = "invoiced"
    session.commit()
    return rows


@pytest.fixture()
def client(session, org_id, site_id):
    """TestClient whose requests run on the same session/engine as the test."""

    from app.main import app

    with TestClient(app) as c:
        yield _Client(c, org_id, site_id)


class _Client:
    """Small header helper so a test reads as one role's point of view."""

    def __init__(self, client: TestClient, org_id: uuid.UUID, site_id: uuid.UUID) -> None:
        self._c = client
        self.org_id = org_id
        self.site_id = site_id

    def headers(self, role: str = "sales_consultant", actor_id: uuid.UUID | None = None) -> dict[str, str]:
        return {
            "X-Actor-Id": str(actor_id or uuid.uuid4()),
            "X-Actor-Role": role,
            "X-Org-Id": str(self.org_id),
            "X-Site-Id": str(self.site_id),
        }

    def post(self, path: str, *, role: str = "sales_consultant", actor_id: uuid.UUID | None = None, **kw):
        return self._c.post(path, headers=self.headers(role, actor_id), **kw)

    def get(self, path: str, *, role: str = "sales_consultant", **kw):
        return self._c.get(path, headers=self.headers(role), **kw)
