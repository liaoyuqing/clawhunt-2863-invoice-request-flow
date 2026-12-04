"""AC3: in payment-first mode an unsettled instalment cannot be invoiced (422)."""

from __future__ import annotations

from app.models import InvoiceAdapterSettings


def _flip_to_payment_first(session, org_id):
    row = session.query(InvoiceAdapterSettings).filter_by(org_id=org_id).one()
    row.timing_mode = "payment_first"
    session.commit()


def _post(client, ids, **extra):
    payload = {
        "installment_ids": [str(i) for i in ids],
        "invoice_type": "vat_normal",
        "buyer_title": "Fictional Harbour Trading Ltd",
        "buyer_tax_no": "91310000MA1FL0TEST",
    }
    payload.update(extra)
    return client.post("/api/finance/invoice-requests", json=payload)


def test_unsettled_installment_rejected_under_payment_first(client, seeded, installments, session, org_id):
    _flip_to_payment_first(session, org_id)
    response = _post(client, [installments["unpaid"].id])
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "PAYMENT_NOT_SETTLED"
    assert response.json()["details"]["timing_mode"] == "payment_first"


def test_settled_installment_accepted_under_payment_first(client, seeded, installments, session, org_id):
    _flip_to_payment_first(session, org_id)
    response = _post(client, [installments["first"].id])
    assert response.status_code == 201, response.text
    assert response.json()["timing_mode"] == "payment_first"


def test_body_override_switches_mode_for_one_request(client, seeded, installments):
    # Org default stays invoice_first; the request body asks for payment_first.
    response = _post(client, [installments["unpaid"].id], timing_mode="payment_first")
    assert response.status_code == 422
    assert response.json()["code"] == "PAYMENT_NOT_SETTLED"


def test_invoice_first_allows_unsettled_installment(client, seeded, installments):
    response = _post(client, [installments["unpaid"].id])
    assert response.status_code == 201, response.text
    assert response.json()["timing_mode"] == "invoice_first"
