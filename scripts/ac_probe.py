"""Machine-readable acceptance evidence for AC1-AC4.

Runs the real HTTP layer (TestClient) against the real PostgreSQL schema, then
writes docs/checks/ac-states.log with one fixed-field line per assertion:

    AC | item | expected | actual | evidence

Exit code is non-zero if any assertion fails, so the log cannot be produced
from a red run.
"""

from __future__ import annotations

import os
import sys
import uuid

# Make the project importable when the script is run directly from scripts/.
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import get_engine, get_session_factory
from app.models import (
    Installment,
    InvoiceAdapterSettings,
    InvoiceRequest,
    InvoiceRequestInstallment,
)
from app.services import seed_mappings

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "checks" / "ac-states.log"
BUYER = {
    "buyer_title": "Fictional Harbour Trading Ltd",
    "buyer_tax_no": "91310000MA1FL0TEST",
}
TABLES = (
    "invoice_request_events",
    "invoice_request_items",
    "invoice_request_installments",
    "invoice_adapter_settings",
    "invoice_requests",
    "invoice_item_mappings",
    "billing_profiles",
    "installments",
)

lines: list[str] = []
failures = 0


def record(ac: str, item: str, expected: object, actual: object, evidence: str) -> None:
    global failures
    ok = str(expected) == str(actual)
    if not ok:
        failures += 1
    marker = "PASS" if ok else "FAIL"
    lines.append(f"AC{ac} | {item} | {expected} | {actual} | {evidence} | {marker}")


def headers(org: uuid.UUID, site: uuid.UUID, role: str) -> dict[str, str]:
    return {
        "X-Actor-Id": str(uuid.uuid4()),
        "X-Actor-Role": role,
        "X-Org-Id": str(org),
        "X-Site-Id": str(site),
    }


def setup(session, org: uuid.UUID, site: uuid.UUID) -> dict[str, Installment]:
    contracts = {k: uuid.uuid4() for k in ("c1", "c2")}
    company = uuid.uuid4()
    rows = {
        "a": dict(contract_id=contracts["c1"], period_no=1, category="membership_fee", amount_cents=600000, settlement_status="settled"),
        "b": dict(contract_id=contracts["c1"], period_no=2, category="rent", amount_cents=300000, settlement_status="settled"),
        "deposit": dict(contract_id=contracts["c1"], period_no=3, category="deposit", amount_cents=200000, settlement_status="settled"),
        "unpaid": dict(contract_id=contracts["c2"], period_no=1, category="service_fee", amount_cents=100000, settlement_status="unsettled"),
        "invoiced": dict(contract_id=contracts["c2"], period_no=2, category="membership_fee", amount_cents=150000, settlement_status="settled"),
    }
    made: dict[str, Installment] = {}
    for key, spec in rows.items():
        row = Installment(
            org_id=org,
            site_id=site,
            company_id=company,
            currency="CNY",
            due_date=datetime.now(UTC) + timedelta(days=30),
            invoice_status="invoiced" if key == "invoiced" else "not_invoiced",
            **spec,
        )
        session.add(row)
        made[key] = row
    session.commit()
    return made


def main() -> int:
    url = os.environ.get("FIN_DB_URL", "").strip()
    if not url:
        print("FIN_DB_URL is not set", file=sys.stderr)
        return 2

    from app.main import app

    with get_engine().begin() as conn:
        conn.execute(text("truncate table " + ", ".join("fin2863." + t for t in TABLES) + " cascade"))

    session = get_session_factory()()
    org, site = uuid.uuid4(), uuid.uuid4()
    seed_mappings(session, org, site)
    session.add(
        InvoiceAdapterSettings(
            org_id=org, site_id=site, timing_mode="invoice_first",
            adapter_name="local_sync", adapter_mode="sync", fail_next_count=0,
        )
    )
    session.commit()
    rows = setup(session, org, site)

    client = TestClient(app)

    # ---- AC1: two instalments -> issued, both invoiced ---------------------
    created = client.post(
        "/api/finance/invoice-requests",
        headers=headers(org, site, "sales_consultant"),
        json={"installment_ids": [str(rows["a"].id), str(rows["b"].id)], "invoice_type": "vat_normal", **BUYER},
    )
    record("1", "create_status", 201, created.status_code, "http POST /api/finance/invoice-requests")
    request_body = created.json()
    record("1", "status_after_create", "pending_review", request_body["status"], "response.status")
    record("1", "amount_total_cents", 900000, request_body["amount_total_cents"], "response.amount_total_cents")
    record("1", "tax_total_cents", 58733, request_body["tax_total_cents"], "response.tax_total_cents")
    record("1", "line_items", 2, len(request_body["items"]), "response.items")
    record("1", "line_tax_first", 33962, request_body["items"][0]["tax_amount_cents"], "response.items[0]")
    record("1", "line_tax_second", 24771, request_body["items"][1]["tax_amount_cents"], "response.items[1]")

    reviewed = client.post(
        f"/api/finance/invoice-requests/{request_body['id']}/review",
        headers=headers(org, site, "finance"),
        json={"approve": True},
    )
    record("1", "review_status", 200, reviewed.status_code, "http POST .../review")
    reviewed_body = reviewed.json()
    record("1", "status_after_approval", "issued", reviewed_body["status"], "response.status")
    record("1", "invoice_no_present", "yes", "yes" if reviewed_body["invoice_no"] else "no", "response.invoice_no")

    session.expire_all()
    record("1", "installment_a_invoice_status", "invoiced", session.get(Installment, rows["a"].id).invoice_status, "fin2863.installments")
    record("1", "installment_b_invoice_status", "invoiced", session.get(Installment, rows["b"].id).invoice_status, "fin2863.installments")
    links = session.query(InvoiceRequestInstallment).filter_by(request_id=request_body["id"]).all()
    record("1", "join_rows", 2, len(links), "fin2863.invoice_request_installments")
    record("1", "join_rows_invoiced", 2, sum(1 for link in links if link.invoice_status == "invoiced"), "fin2863.invoice_request_installments")
    stored = session.get(InvoiceRequest, request_body["id"])
    record("1", "stored_status", "issued", stored.status, "fin2863.invoice_requests")

    # ---- AC2: deposit 422, already-invoiced 409 ---------------------------
    deposit = client.post(
        "/api/finance/invoice-requests",
        headers=headers(org, site, "sales_consultant"),
        json={"installment_ids": [str(rows["deposit"].id)], "invoice_type": "vat_normal", **BUYER},
    )
    record("2", "deposit_http_status", 422, deposit.status_code, "http POST with deposit installment")
    record("2", "deposit_error_code", "DEPOSIT_NOT_INVOICEABLE", deposit.json()["code"], "response.code")

    already = client.post(
        "/api/finance/invoice-requests",
        headers=headers(org, site, "sales_consultant"),
        json={"installment_ids": [str(rows["invoiced"].id)], "invoice_type": "vat_normal", **BUYER},
    )
    record("2", "already_invoiced_http_status", 409, already.status_code, "http POST with invoiced installment")
    record("2", "already_invoiced_error_code", "CONFLICT", already.json()["code"], "response.code")

    repeat = client.post(
        "/api/finance/invoice-requests",
        headers=headers(org, site, "sales_consultant"),
        json={"installment_ids": [str(rows["a"].id)], "invoice_type": "vat_normal", **BUYER},
    )
    record("2", "repeat_application_http_status", 409, repeat.status_code, "http POST reusing an issued installment")

    # ---- AC3: payment-first rejects unsettled -----------------------------
    settings_row = session.query(InvoiceAdapterSettings).filter_by(org_id=org).one()
    settings_row.timing_mode = "payment_first"
    session.commit()

    unsettled = client.post(
        "/api/finance/invoice-requests",
        headers=headers(org, site, "sales_consultant"),
        json={"installment_ids": [str(rows["unpaid"].id)], "invoice_type": "vat_normal", **BUYER},
    )
    record("3", "unsettled_under_payment_first_http_status", 422, unsettled.status_code, "http POST payment_first + unsettled")
    record("3", "unsettled_error_code", "PAYMENT_NOT_SETTLED", unsettled.json()["code"], "response.code")
    record("3", "unsettled_detail_mode", "payment_first", unsettled.json()["details"].get("timing_mode"), "response.details")

    # ---- AC4: sales consultant cannot review -----------------------------
    pending = client.post(
        "/api/finance/invoice-requests",
        headers=headers(org, site, "sales_consultant"),
        json={"installment_ids": [str(rows["unpaid"].id)], "invoice_type": "vat_normal", **BUYER, "timing_mode": "invoice_first"},
    )
    record("4", "create_for_review_status", 201, pending.status_code, "http POST invoice_first")
    forbidden = client.post(
        f"/api/finance/invoice-requests/{pending.json()['id']}/review",
        headers=headers(org, site, "sales_consultant"),
        json={"approve": True},
    )
    record("4", "sales_review_http_status", 403, forbidden.status_code, "http POST .../review as sales_consultant")
    record("4", "sales_review_error_code", "FORBIDDEN", forbidden.json()["code"], "response.code")

    session.expire_all()
    untouched = session.get(InvoiceRequest, pending.json()["id"])
    record("4", "request_untouched_after_403", "pending_review", untouched.status, "fin2863.invoice_requests")

    # ---- restore the demo organisation to invoice_first -------------------
    settings_row.timing_mode = "invoice_first"
    session.commit()
    session.close()

    header = (
        "# AC state evidence, generated by scripts/ac_probe.py\n"
        f"# generated_at={datetime.now(UTC).isoformat(timespec='seconds')}\n"
        "# fields: AC | item | expected | actual | evidence | result\n"
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    print(header.rstrip())
    for line in lines:
        print(line)
    passed = sum(1 for line in lines if line.endswith("| PASS"))
    print(f"SUMMARY: checks={len(lines)} passed={passed} failed={failures}")
    print("RESULT: " + ("PASS" if failures == 0 else "FAIL"))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
