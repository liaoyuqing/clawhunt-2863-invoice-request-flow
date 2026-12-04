"""Rules beyond the four acceptance criteria: failure, retry, callback, header, tenancy."""

from __future__ import annotations

import uuid

from app.models import Installment, InvoiceAdapterSettings, InvoiceRequest, InvoiceRequestEvent


def _post(client, ids, **extra):
    payload = {
        "installment_ids": [str(i) for i in ids],
        "invoice_type": "vat_normal",
        "buyer_title": "Fictional Harbour Trading Ltd",
        "buyer_tax_no": "91310000MA1FL0TEST",
    }
    payload.update(extra)
    return client.post("/api/finance/invoice-requests", json=payload)


def _arm_failure(session, org_id, count=1, code="GATEWAY_TIMEOUT"):
    row = session.query(InvoiceAdapterSettings).filter_by(org_id=org_id).one()
    row.fail_next_count = count
    row.fail_code = code
    session.commit()


def test_adapter_failure_marks_request_failed(client, seeded, installments, session, org_id):
    _arm_failure(session, org_id)
    created = _post(client, [installments["first"].id]).json()
    reviewed = client.post(
        f"/api/finance/invoice-requests/{created['id']}/review",
        role="finance",
        json={"approve": True},
    )
    assert reviewed.status_code == 200
    body = reviewed.json()
    assert body["status"] == "failed"
    assert body["last_error_code"] == "GATEWAY_TIMEOUT"
    assert body["retry_count"] == 1
    assert body["invoice_no"] is None


def test_retry_after_failure_keeps_the_same_request_no(client, seeded, installments, session, org_id):
    _arm_failure(session, org_id)
    created = _post(client, [installments["first"].id]).json()
    failed = client.post(
        f"/api/finance/invoice-requests/{created['id']}/review",
        role="finance",
        json={"approve": True},
    ).json()
    assert failed["status"] == "failed"
    request_no_before = failed["request_no"]

    retried = client.post(f"/api/finance/invoice-requests/{created['id']}/retry", role="finance")
    assert retried.status_code == 200, retried.text
    body = retried.json()
    assert body["status"] == "issued"
    assert body["request_no"] == request_no_before
    assert body["retry_count"] == 1


def test_retry_only_applies_to_failed_requests(client, seeded, installments):
    created = _post(client, [installments["first"].id]).json()
    response = client.post(f"/api/finance/invoice-requests/{created['id']}/retry", role="finance")
    assert response.status_code == 409
    assert response.json()["code"] == "INVALID_STATE_TRANSITION"


def test_async_adapter_completes_through_callback(client, seeded, installments, session, org_id):
    settings_row = session.query(InvoiceAdapterSettings).filter_by(org_id=org_id).one()
    settings_row.adapter_name = "local_async"
    settings_row.adapter_mode = "async"
    session.commit()

    created = _post(client, [installments["second"].id]).json()
    reviewed = client.post(
        f"/api/finance/invoice-requests/{created['id']}/review",
        role="finance",
        json={"approve": True},
    ).json()
    assert reviewed["status"] == "issuing"
    assert reviewed["invoice_no"] is None

    callback = client.post(
        "/api/finance/invoice-requests/callback",
        json={"request_no": reviewed["request_no"], "status": "issued", "invoice_no": "FP-2026-000123"},
    )
    assert callback.status_code == 200, callback.text
    body = callback.json()
    assert body["status"] == "issued"
    assert body["invoice_no"] == "FP-2026-000123"

    session.expire_all()
    assert session.get(Installment, installments["second"].id).invoice_status == "invoiced"


def test_duplicate_callback_is_idempotent(client, seeded, installments, session, org_id):
    settings_row = session.query(InvoiceAdapterSettings).filter_by(org_id=org_id).one()
    settings_row.adapter_name = "local_async"
    session.commit()
    created = _post(client, [installments["first"].id]).json()
    reviewed = client.post(
        f"/api/finance/invoice-requests/{created['id']}/review",
        role="finance",
        json={"approve": True},
    ).json()
    payload = {"request_no": reviewed["request_no"], "status": "issued", "invoice_no": "FP-DUP-1"}
    first = client.post("/api/finance/invoice-requests/callback", json=payload)
    second = client.post("/api/finance/invoice-requests/callback", json=payload)
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["invoice_no"] == second.json()["invoice_no"] == "FP-DUP-1"


def test_callback_failure_moves_request_to_failed(client, seeded, installments, session, org_id):
    settings_row = session.query(InvoiceAdapterSettings).filter_by(org_id=org_id).one()
    settings_row.adapter_name = "local_async"
    session.commit()
    created = _post(client, [installments["first"].id]).json()
    reviewed = client.post(
        f"/api/finance/invoice-requests/{created['id']}/review",
        role="finance",
        json={"approve": True},
    ).json()
    callback = client.post(
        "/api/finance/invoice-requests/callback",
        json={"request_no": reviewed["request_no"], "status": "failed", "message": "tax bureau rejected"},
    )
    assert callback.status_code == 200
    assert callback.json()["status"] == "failed"
    assert callback.json()["last_error_code"] == "ADAPTER_CALLBACK_FAILED"


def test_missing_billing_header_blocks_submission(client, seeded, installments):
    response = client.post(
        "/api/finance/invoice-requests",
        json={
            "installment_ids": [str(installments["first"].id)],
            "invoice_type": "vat_normal",
            "buyer_title": "Fictional Harbour Trading Ltd",
        },
    )
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "BILLING_PROFILE_INCOMPLETE"
    assert body["details"]["missing_fields"] == ["buyer_tax_no"]


def test_missing_header_is_allowed_while_draft(client, seeded, installments):
    response = client.post(
        "/api/finance/invoice-requests",
        json={
            "installment_ids": [str(installments["second"].id)],
            "invoice_type": "vat_normal",
            "submit": False,
        },
    )
    assert response.status_code == 201
    assert response.json()["status"] == "draft"


def test_selection_spanning_two_companies_is_rejected(client, seeded, session, org_id, site_id):
    from tests.conftest import make_installment

    a = make_installment(
        session, org_id=org_id, site_id=site_id, company_id=uuid.uuid4(), contract_id=uuid.uuid4(),
        period_no=1, category="membership_fee", amount_cents=100000,
    )
    b = make_installment(
        session, org_id=org_id, site_id=site_id, company_id=uuid.uuid4(), contract_id=uuid.uuid4(),
        period_no=1, category="rent", amount_cents=100000,
    )
    response = _post(client, [a.id, b.id])
    assert response.status_code == 422
    assert "same company" in response.json()["message"]


def test_unknown_installment_id_is_not_found(client, seeded):
    response = _post(client, [uuid.uuid4()])
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_cancel_releases_the_claim(client, seeded, installments, session):
    created = _post(client, [installments["first"].id], submit=False).json()
    canceled = client.post(f"/api/finance/invoice-requests/{created['id']}/cancel", json={"reason": "duplicate"})
    assert canceled.status_code == 200
    assert canceled.json()["status"] == "canceled"
    session.expire_all()
    assert session.get(Installment, installments["first"].id).invoice_status == "not_invoiced"


def test_audit_trail_records_every_transition(client, seeded, installments, session):
    created = _post(client, [installments["first"].id]).json()
    client.post(
        f"/api/finance/invoice-requests/{created['id']}/review",
        role="finance",
        json={"approve": True},
    )
    session.expire_all()
    events = (
        session.query(InvoiceRequestEvent)
        .filter_by(request_id=created["id"])
        .order_by(InvoiceRequestEvent.created_at)
        .all()
    )
    sequence = [(e.event, e.to_status) for e in events]
    assert ("created", "draft") in sequence
    assert ("transition:pending_review", "pending_review") in sequence
    assert ("transition:approved", "approved") in sequence
    assert ("transition:issuing", "issuing") in sequence
    assert ("transition:issued", "issued") in sequence


def test_list_is_scoped_to_the_organisation(client, seeded, installments):
    _post(client, [installments["first"].id])
    body = client.get("/api/finance/invoice-requests").json()
    assert len(body) == 1
    assert body[0]["status"] == "pending_review"
    filtered = client.get("/api/finance/invoice-requests?status=issued").json()
    assert filtered == []


def test_updated_at_moves_on_direct_sql(session, seeded, org_id, site_id, installments):
    """The trigger, not the ORM, is what keeps updated_at honest."""

    from sqlalchemy import text

    before = session.get(Installment, installments["first"].id).updated_at
    session.execute(
        text("update fin2863.installments set amount_cents = amount_cents where id = :i"),
        {"i": installments["first"].id},
    )
    session.commit()
    session.expire_all()
    after = session.get(Installment, installments["first"].id).updated_at
    assert after > before


def test_mappings_endpoint_lists_seeded_categories(client, seeded):
    body = client.get("/api/finance/invoice-item-mappings").json()
    categories = {row["category"]: row for row in body}
    assert set(categories) == {"membership_fee", "rent", "service_fee", "deposit"}
    assert categories["deposit"]["invoiceable"] is False
    assert categories["rent"]["tax_rate_bp"] == 900
