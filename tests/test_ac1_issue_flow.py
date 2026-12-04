"""AC1: selecting two instalments and getting finance approval issues both.

Entry point : POST /api/finance/invoice-requests  ->  POST .../{id}/review
Input       : two invoiceable instalments of the same company, complete header
Expected    : request status issued, both instalments invoiced, totals summed
"""

from __future__ import annotations

from app.models import Installment, InvoiceRequest, InvoiceRequestInstallment


def _create(client, rows, submit=True):
    return client.post(
        "/api/finance/invoice-requests",
        json={
            "installment_ids": [str(rows["first"].id), str(rows["second"].id)],
            "invoice_type": "vat_normal",
            "buyer_title": "Fictional Harbour Trading Ltd",
            "buyer_tax_no": "91310000MA1FL0TEST",
            "submit": submit,
        },
    )


def test_two_installments_issue_after_approval(client, seeded, installments, session):
    created = _create(client, installments)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "pending_review"
    assert body["amount_total_cents"] == 900000
    assert body["request_no"].startswith("INV-")

    reviewed = client.post(
        f"/api/finance/invoice-requests/{body['id']}/review",
        role="finance",
        json={"approve": True},
    )
    assert reviewed.status_code == 200, reviewed.text
    issued = reviewed.json()
    assert issued["status"] == "issued"
    assert issued["invoice_no"]
    assert issued["issued_at"] is not None

    session.expire_all()
    for key in ("first", "second"):
        row = session.get(Installment, installments[key].id)
        assert row.invoice_status == "invoiced"

    links = session.query(InvoiceRequestInstallment).filter_by(request_id=issued["id"]).all()
    assert len(links) == 2
    assert {link.invoice_status for link in links} == {"invoiced"}

    request = session.get(InvoiceRequest, issued["id"])
    assert request.status == "issued"
    assert request.amount_total_cents == 900000


def test_line_items_follow_mapping_and_sum_to_total(client, seeded, installments):
    created = _create(client, installments)
    items = created.json()["items"]
    assert [i["category"] for i in items] == ["membership_fee", "rent"]
    assert items[0]["item_name"] == "Annual membership service fee"
    assert items[0]["tax_rate_bp"] == 600
    assert items[1]["tax_rate_bp"] == 900
    assert sum(i["amount_cents"] for i in items) == created.json()["amount_total_cents"]
    # 600000 at 6% inclusive -> tax 33962.26 -> 33962 cents
    assert items[0]["tax_amount_cents"] == 33962
    # 300000 at 9% inclusive -> tax 24770.64 -> 24771 cents
    assert items[1]["tax_amount_cents"] == 24771
    assert created.json()["tax_total_cents"] == 58733


def test_draft_can_be_created_then_submitted(client, seeded, installments):
    created = _create(client, installments, submit=False)
    assert created.status_code == 201
    assert created.json()["status"] == "draft"
    request_id = created.json()["id"]

    submitted = client.post(f"/api/finance/invoice-requests/{request_id}/submit")
    assert submitted.status_code == 200
    assert submitted.json()["status"] == "pending_review"
    assert submitted.json()["submitted_at"] is not None


def test_submit_twice_is_rejected(client, seeded, installments):
    created = _create(client, installments).json()
    again = client.post(f"/api/finance/invoice-requests/{created['id']}/submit")
    assert again.status_code == 409
    assert again.json()["code"] == "INVALID_STATE_TRANSITION"
