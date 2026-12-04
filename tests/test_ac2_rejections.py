"""AC2: a deposit cannot be invoiced (422) and a claimed instalment is refused (409)."""

from __future__ import annotations


def _post(client, ids, **extra):
    payload = {
        "installment_ids": [str(i) for i in ids],
        "invoice_type": "vat_normal",
        "buyer_title": "Fictional Harbour Trading Ltd",
        "buyer_tax_no": "91310000MA1FL0TEST",
    }
    payload.update(extra)
    return client.post("/api/finance/invoice-requests", json=payload)


def test_deposit_installment_returns_422(client, seeded, installments):
    response = _post(client, [installments["deposit"].id])
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == "DEPOSIT_NOT_INVOICEABLE"
    assert body["details"]["period_no"] == 3


def test_deposit_mixed_with_payable_line_still_returns_422(client, seeded, installments):
    response = _post(client, [installments["first"].id, installments["deposit"].id])
    assert response.status_code == 422
    assert response.json()["code"] == "DEPOSIT_NOT_INVOICEABLE"


def test_already_invoiced_installment_returns_409(client, seeded, installments):
    response = _post(client, [installments["already"].id])
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "CONFLICT"
    assert response.json()["details"]["invoice_status"] == "invoiced"


def test_second_application_for_same_installment_returns_409(client, seeded, installments):
    first = _post(client, [installments["first"].id])
    assert first.status_code == 201
    second = _post(client, [installments["first"].id])
    assert second.status_code == 409
    assert second.json()["details"]["invoice_status"] == "invoicing"


def test_already_invoiced_line_inside_a_multi_line_selection_returns_409(client, seeded, installments):
    response = _post(client, [installments["second"].id, installments["already"].id])
    assert response.status_code == 409
