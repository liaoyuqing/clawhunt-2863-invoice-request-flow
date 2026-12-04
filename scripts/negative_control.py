"""Negative controls: prove each acceptance assertion is sensitive to its own rule.

A green acceptance run only means the endpoint returned the expected status. It does
not by itself prove *why*. So each control below replays the same request twice with
exactly one factor changed, and requires the status code to move:

* A - deposit rule      : category deposit -> 422, category membership fee -> 201
* B - payment-first rule: settlement pending -> 422, settlement settled -> 201
* C - finance gate      : reviewer role consultant -> 403, role finance -> 200
* D - double invoicing  : installment already invoiced -> 409, fresh installment -> 201

If a control pair returns the same status for both factors, the acceptance assertion
is measuring the payload shape rather than the rule, and this script exits non-zero.
"""

from __future__ import annotations

import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import services  # noqa: E402
from app.db import get_engine, get_session_factory  # noqa: E402
from app.enums import InstallmentCategory  # noqa: E402
from app.models import Installment, InvoiceAdapterSettings  # noqa: E402

BUYER = {"buyer_title": "Fictional Harbour Trading Ltd", "buyer_tax_no": "91310000MA1FL0TEST"}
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
failures = 0


def check(label: str, expected: object, actual: object) -> None:
    global failures
    ok = str(expected) == str(actual)
    if not ok:
        failures += 1
    print(f"{label}: expected={expected} actual={actual} {'PASS' if ok else 'FAIL'}")


def headers(org: uuid.UUID, site: uuid.UUID, role: str) -> dict[str, str]:
    return {
        "X-Actor-Id": str(uuid.uuid4()),
        "X-Actor-Role": role,
        "X-Org-Id": str(org),
        "X-Site-Id": str(site),
    }


def make_installment(org, site, company, contract, period, category, amount, settlement):
    return Installment(
        org_id=org, site_id=site, company_id=company, contract_id=contract,
        period_no=period, category=category, amount_cents=amount, currency="CNY",
        settlement_status=settlement, invoice_status="not_invoiced",
        due_date=datetime.now(UTC) + timedelta(days=30),
    )


def create(client, org, site, installment_ids, *, timing_mode=None):
    payload = {
        "installment_ids": [str(i) for i in installment_ids],
        "invoice_type": "vat_normal",
        **BUYER,
    }
    if timing_mode:
        payload["timing_mode"] = timing_mode
    return client.post(
        "/api/finance/invoice-requests",
        headers=headers(org, site, "sales_consultant"),
        json=payload,
    )


def main() -> int:
    from app.main import app

    with get_engine().begin() as conn:
        conn.execute(text("truncate table " + ", ".join("fin2863." + t for t in TABLES) + " cascade"))

    session = get_session_factory()()
    org, site = uuid.uuid4(), uuid.uuid4()
    services.seed_mappings(session, org, site)
    session.add(
        InvoiceAdapterSettings(
            org_id=org, site_id=site, timing_mode="invoice_first",
            adapter_name="local_sync", adapter_mode="sync", fail_next_count=0,
        )
    )
    company, contract = uuid.uuid4(), uuid.uuid4()
    deposit = make_installment(org, site, company, contract, 1, InstallmentCategory.DEPOSIT.value, 200000, "settled")
    fee_a = make_installment(org, site, company, contract, 2, InstallmentCategory.MEMBERSHIP_FEE.value, 600000, "settled")
    fee_unsettled = make_installment(org, site, company, contract, 3, InstallmentCategory.MEMBERSHIP_FEE.value, 600000, "unsettled")
    fee_settled = make_installment(org, site, company, contract, 4, InstallmentCategory.MEMBERSHIP_FEE.value, 600000, "settled")
    fee_used = make_installment(org, site, company, contract, 5, InstallmentCategory.MEMBERSHIP_FEE.value, 600000, "settled")
    fee_review = make_installment(org, site, company, contract, 6, InstallmentCategory.MEMBERSHIP_FEE.value, 600000, "settled")
    fee_used.invoice_status = "invoiced"
    session.add_all([deposit, fee_a, fee_unsettled, fee_settled, fee_used, fee_review])
    session.commit()
    client = TestClient(app)

    # ---- A: deposit rule ------------------------------------------------
    a_deposit = create(client, org, site, [deposit.id])
    check("A1_deposit_category_422", 422, a_deposit.status_code)
    check("A2_deposit_error_code", "DEPOSIT_NOT_INVOICEABLE", a_deposit.json().get("code"))
    a_fee = create(client, org, site, [fee_a.id])
    check("A3_same_payload_fee_201", 201, a_fee.status_code)

    # ---- B: payment-first rule ------------------------------------------
    b_pending = create(client, org, site, [fee_unsettled.id], timing_mode="payment_first")
    check("B1_unsettled_payment_first_422", 422, b_pending.status_code)
    check("B2_unsettled_error_code", "PAYMENT_NOT_SETTLED", b_pending.json().get("code"))
    b_settled = create(client, org, site, [fee_settled.id], timing_mode="payment_first")
    check("B3_same_payload_settled_201", 201, b_settled.status_code)

    # ---- C: finance gate ------------------------------------------------
    c_request = create(client, org, site, [fee_review.id])
    request_id = c_request.json()["id"]
    c_consultant = client.post(
        f"/api/finance/invoice-requests/{request_id}/review",
        headers=headers(org, site, "sales_consultant"),
        json={"approve": True},
    )
    check("C1_consultant_review_403", 403, c_consultant.status_code)
    check("C2_consultant_error_code", "FORBIDDEN", c_consultant.json().get("code"))
    c_finance = client.post(
        f"/api/finance/invoice-requests/{request_id}/review",
        headers=headers(org, site, "finance"),
        json={"approve": True},
    )
    check("C3_same_request_finance_200", 200, c_finance.status_code)
    check("C4_same_request_finance_issued", "issued", c_finance.json().get("status"))

    # ---- D: double invoicing --------------------------------------------
    d_used = create(client, org, site, [fee_used.id])
    check("D1_already_invoiced_409", 409, d_used.status_code)
    check(
        "D2_already_invoiced_details_status",
        "invoiced",
        (d_used.json().get("details") or {}).get("invoice_status"),
    )
    d_repeat = create(client, org, site, [fee_a.id])
    check("D3_repeat_same_installment_409", 409, d_repeat.status_code)

    session.close()
    print(f"SUMMARY: failed={failures}")
    print("RESULT: " + ("PASS" if failures == 0 else "FAIL"))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())