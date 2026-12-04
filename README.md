# Invoice request flow (membership space platform, finance module)

Backend slice of the membership-space platform: **invoice application flow** —
pick one or more instalments of the same company, submit for finance review,
approve, issue through an adapter, and write the result back onto the request
and every instalment.

```
draft -> pending_review -> approved -> issuing -> issued
                             \-> rejected          \-> failed (retryable)
```

- Stack: Python 3.11, FastAPI, SQLAlchemy 2.0 (typed ORM), Alembic, PostgreSQL 16.
- Money is stored and transported as **integer cents** everywhere.
- Every business table carries `id (UUID), org_id, site_id, created_at,
  created_by, updated_at, deleted_at` (soft delete) and lives in the dedicated
  schema `fin2863`.
- Configuration and secrets are read from the process environment only.
- No third-party SDK that ships data abroad is used; the adapter layer is local.

## Contents

| Path | What it is |
| --- | --- |
| `app/models.py` | 8 ORM models, constraints, indexes, non-negative guards |
| `app/services.py` | the whole rule set (selection, review, issue, retry, callback, cancel) |
| `app/api.py` | HTTP endpoints and the error envelope |
| `app/adapters.py` | `InvoiceAdapter` protocol plus sync and async local adapters |
| `app/iam.py` | S2-IAM stand-in (headers) and the role gates |
| `alembic/versions/0001_invoice_flow_baseline.py` | schema and `updated_at` triggers, symmetric downgrade |
| `scripts/seed_mappings.py` | seeds `invoice_item_mappings` (4 categories) |
| `scripts/ac_probe.py` | drives AC1-AC4 over real HTTP, writes `docs/checks/ac-states.log` |
| `scripts/negative_control.py` | factor-swap controls: each rule is replayed with the factor changed so the assertion must move |
| `scripts/collect_evidence.py` | runs every command below and stores raw logs under `docs/checks/` |
| `docs/checks/` | real logs produced by `collect_evidence.py` |
| `tests/` | 35 pytest cases (20 acceptance-focused, 15 further rule cases) |

## Requirements

- Python 3.11+
- PostgreSQL 16 (pgvector is not needed for this slice)
- `pip install -r requirements.txt`

## Environment

| Variable | Required | Meaning |
| --- | --- | --- |
| `FIN_DB_URL` | yes | SQLAlchemy URL, `postgresql+psycopg://<user>:<secret>@<host>:<port>/<database>` |
| `FIN_TIMING_MODE` | no | `invoice_first` (default) or `payment_first` |
| `FIN_ADAPTER_NAME` | no | `local_sync` (default) or `local_async` |
| `FIN_REQUEST_NO_PREFIX` | no | prefix of the human-readable request number |
| `FIN_DEFAULT_TAX_RATE_BP` | no | fallback tax rate in basis points |

`.env.example` carries only clearly marked dummy values. No credential is
committed to this repository and the application never reads a secret from a
file.

## Run

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

set FIN_DB_URL=postgresql+psycopg://<user>:<secret>@<host>:<port>/<database>
python -m alembic upgrade head
python scripts\seed_mappings.py
uvicorn app.main:app --port 8000
```

Health probe: `GET /healthz` answers `{"status":"ok"}`.

## Test

```
python -m alembic upgrade head
python -m pytest -q
```

Expected last line: `35 passed`. The suite needs a real PostgreSQL 16 database
because the rules it protects are enforced by real constraints (partial unique
index, check constraints, triggers), not by Python alone.

### What each file proves

| File | Cases | What it pins down |
| --- | --- | --- |
| `tests/test_ac1_issue_flow.py` | 4 | two settled instalments of one company, approve, request becomes `issued`, both instalments `invoiced`, totals and per-line tax, draft then submit, double submit rejected |
| `tests/test_ac2_rejections.py` | 5 | deposit instalment `422 DEPOSIT_NOT_INVOICEABLE` (alone and mixed with a payable line), already invoiced `409 CONFLICT` (alone and inside a multi-line selection), repeat application `409` |
| `tests/test_ac3_timing_mode.py` | 4 | `payment_first` refuses `unsettled` with `422 PAYMENT_NOT_SETTLED`, accepts `settled`, body override switches mode for one request, `invoice_first` allows `unsettled` |
| `tests/test_ac4_permissions.py` | 7 | only `finance` reviews and retries; `sales_consultant` gets `403 FORBIDDEN`; unknown role `403`; missing header `401`; rejection releases the claim; another organisation `404` |
| `tests/test_flow_extras.py` | 15 | state whitelist, adapter failure, retry keeps `request_no`, async callback and its idempotency, billing header gate, cross-company selection, unknown id, cancel, audit trail, list scoping, `updated_at` trigger, mapping endpoint |

Every case asserts on both the HTTP response and a follow-up SQL read, so a
green run means the database really holds the state, not just that a handler
returned a string.

Every test truncates the `fin2863` tables first, so point `FIN_DB_URL` at a
disposable database. To regenerate the evidence pack:

```
python scripts\collect_evidence.py
```

This writes `docs/checks/*.log` and exits non-zero if any step fails. The pack contains
the migration round trip, the pytest run, the acceptance probe and the negative
controls, so a green summary can only come from a green run.

### Negative controls

`scripts/ac_probe.py` proves the expected status codes; `scripts/negative_control.py`
proves the codes come from the rule and not from the payload shape. Each control
replays one request twice with a single factor changed:

```
A  deposit category -> 422   |  membership fee category -> 201
B  unsettled + payment_first -> 422  |  settled + payment_first -> 201
C  consultant reviews -> 403  |  finance reviews the same request -> 200 issued
D  already invoiced -> 409  |  fresh instalment -> 201
```

13 assertions, last line `RESULT: PASS`, exit 0.

## API

All endpoints are under `/api/finance` and require the IAM-stub headers.

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| POST | `/invoice-requests` | sales consultant, finance | create, submitting unless `submit:false` |
| GET | `/invoice-requests` | any known role | list, filter by `status` or `company_id` |
| GET | `/invoice-requests/{id}` | any known role | detail with lines and instalment links |
| POST | `/invoice-requests/{id}/submit` | creator | `draft -> pending_review` |
| POST | `/invoice-requests/{id}/review` | **finance only** | approve (issues) or reject |
| POST | `/invoice-requests/{id}/retry` | **finance only** | `failed -> issuing`, same `request_no` |
| POST | `/invoice-requests/{id}/cancel` | creator, finance | release the claims |
| POST | `/invoice-requests/callback` | adapter | write the issuance result back |
| GET | `/invoice-item-mappings` | any known role | category to line mapping |

Errors use one envelope, `{"code": "...", "message": "...", "details": {...}}`,
with `422` for a rule violation, `409` for a state conflict, `403` for a role
violation, `404` for a cross-tenant or unknown id and `401` for missing headers.

### Request body

```json
{
  "installment_ids": ["<uuid>", "<uuid>"],
  "invoice_type": "vat_normal",
  "buyer_title": "Fictional Harbour Trading Ltd",
  "buyer_tax_no": "91310000MA1FL0TEST",
  "billing_profile_id": null,
  "remark": "Q1 membership and room rental",
  "submit": true,
  "timing_mode": null
}
```

`timing_mode: null` means "use the organisation configuration".

## Business rules and where they live

| Rule | Code | Failure |
| --- | --- | --- |
| All selected instalments belong to one company | `services.validate_selection` | 422 |
| A deposit instalment is never invoiceable | `services.validate_selection` | 422 `DEPOSIT_NOT_INVOICEABLE` |
| An instalment already `invoicing` or `invoiced` is refused | `services.validate_selection` plus the partial unique index | 409 `CONFLICT` |
| `payment_first` accepts settled instalments only | `services.validate_selection`, re-checked on submit | 422 `PAYMENT_NOT_SETTLED` |
| A missing invoice header blocks submission | `services._resolve_billing` | 422 `BILLING_PROFILE_INCOMPLETE` |
| Amount total equals the sum of the selected instalments | `services.create_request` | — |
| Lines are shaped by `invoice_item_mappings` | `services.build_lines` | 422 when a category is unmapped |
| Only finance reviews | `iam.require_finance`, before any read | 403 `FORBIDDEN` |
| Retry keeps the request number | `services.retry_request` reuses the row | — |
| Every transition is audited | `services._record` into `invoice_request_events` | — |

Money split: quoted prices are tax-inclusive, so a line's tax is
`round(amount * rate_bp / (10000 + rate_bp))`, half-up, in integer cents
(`adapters.tax_from_inclusive`). A 600000-cent line at 6% carries 33962 cents
of tax; a 300000-cent line at 9% carries 24771.

## Integration points (stubs to replace)

1. **S2-IAM** — `app/iam.py:resolve_actor` trusts `X-Actor-Id`, `X-Actor-Role`,
   `X-Org-Id`, `X-Site-Id`. Replace its body with a token introspection call;
   `Actor` and every `require_*` gate stay unchanged.
2. **Company and contract master data** — this slice stores `company_id` and
   `contract_id` as UUIDs only; no cross-schema foreign key is declared.
3. **Instalment source** — instalments are read from `fin2863.installments`,
   which another work order populates. Columns consumed: `company_id`,
   `contract_id`, `period_no`, `category`, `amount_cents`, `currency`,
   `settlement_status`, `invoice_status`.
4. **Tax gateway** — `app/adapters.py` defines the `InvoiceAdapter` protocol.
   A production adapter issues the document and returns `IssueResult`. The
   asynchronous variant completes through
   `POST /api/finance/invoice-requests/callback` (or a poller calling
   `services.apply_callback`).

## Testing scope and limits

- The four acceptance criteria are exercised through the real HTTP layer
  against a real PostgreSQL 16 database, and the resulting state is re-read
  from SQL afterwards rather than trusted from the response body.
- The adapter is local and deterministic; no tax gateway is contacted and the
  test path makes no network egress.
- Concurrency: the one-live-claim-per-instalment invariant is enforced by a
  partial unique index, so a racing pair cannot both win. The suite proves the
  index exists and that a duplicate claim is rejected; it does not run two
  operating-system processes in parallel.
- `FIN_DB_URL` must point at a disposable database, because the test suite
  truncates the `fin2863` tables.
