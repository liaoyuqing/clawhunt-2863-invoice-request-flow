"""AC4: only finance may review; a sales consultant gets 403."""

from __future__ import annotations

import uuid


def _create(client, installment_id):
    return client.post(
        "/api/finance/invoice-requests",
        json={
            "installment_ids": [str(installment_id)],
            "invoice_type": "vat_normal",
            "buyer_title": "Fictional Harbour Trading Ltd",
            "buyer_tax_no": "91310000MA1FL0TEST",
        },
    )


def test_sales_consultant_cannot_review(client, seeded, installments):
    created = _create(client, installments["first"].id)
    assert created.status_code == 201
    response = client.post(
        f"/api/finance/invoice-requests/{created.json()['id']}/review",
        role="sales_consultant",
        json={"approve": True},
    )
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "FORBIDDEN"


def test_sales_consultant_cannot_retry(client, seeded, installments):
    created = _create(client, installments["first"].id).json()
    response = client.post(f"/api/finance/invoice-requests/{created['id']}/retry", role="sales_consultant")
    assert response.status_code == 403


def test_unknown_role_is_forbidden_on_every_endpoint(client):
    response = client.get("/api/finance/invoice-requests", role="marketing")
    assert response.status_code == 403


def test_missing_identity_header_is_unauthenticated(client):
    response = client._c.get("/api/finance/invoice-requests")
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


def test_finance_may_review(client, seeded, installments):
    created = _create(client, installments["first"].id).json()
    response = client.post(
        f"/api/finance/invoice-requests/{created['id']}/review",
        role="finance",
        json={"approve": True},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "issued"


def test_rejection_releases_the_installment(client, seeded, installments, session):
    from app.models import Installment

    created = _create(client, installments["first"].id).json()
    response = client.post(
        f"/api/finance/invoice-requests/{created['id']}/review",
        role="finance",
        json={"approve": False, "reason": "tax number does not match the contract"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    session.expire_all()
    assert session.get(Installment, installments["first"].id).invoice_status == "not_invoiced"


def test_request_from_another_org_is_not_found(client, seeded, installments):
    created = _create(client, installments["first"].id).json()
    other_org = uuid.uuid4()
    response = client._c.get(
        f"/api/finance/invoice-requests/{created['id']}",
        headers={
            "X-Actor-Id": str(uuid.uuid4()),
            "X-Actor-Role": "finance",
            "X-Org-Id": str(other_org),
            "X-Site-Id": str(uuid.uuid4()),
        },
    )
    assert response.status_code == 404
