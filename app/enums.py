"""Enumerations shared by the service layer and the API schema."""

from __future__ import annotations

from enum import StrEnum


class InstallmentCategory(StrEnum):
    MEMBERSHIP_FEE = "membership_fee"
    RENT = "rent"
    SERVICE_FEE = "service_fee"
    DEPOSIT = "deposit"


class SettlementStatus(StrEnum):
    UNSETTLED = "unsettled"
    SETTLED = "settled"


class InstallmentInvoiceStatus(StrEnum):
    NOT_INVOICED = "not_invoiced"
    INVOICING = "invoicing"
    INVOICED = "invoiced"
    CANCELED = "canceled"


class RequestStatus(StrEnum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    ISSUING = "issuing"
    ISSUED = "issued"
    FAILED = "failed"
    REJECTED = "rejected"
    CANCELED = "canceled"


TERMINAL_STATUSES = frozenset(
    {RequestStatus.ISSUED.value, RequestStatus.REJECTED.value, RequestStatus.CANCELED.value}
)

# Only these edges are legal. Every service transition goes through the map
# so an out-of-order call fails loudly instead of writing a half state.
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    RequestStatus.DRAFT.value: frozenset({RequestStatus.PENDING_REVIEW.value, RequestStatus.CANCELED.value}),
    RequestStatus.PENDING_REVIEW.value: frozenset(
        {RequestStatus.APPROVED.value, RequestStatus.REJECTED.value}
    ),
    RequestStatus.APPROVED.value: frozenset({RequestStatus.ISSUING.value, RequestStatus.ISSUED.value}),
    RequestStatus.ISSUING.value: frozenset({RequestStatus.ISSUED.value, RequestStatus.FAILED.value}),
    RequestStatus.FAILED.value: frozenset({RequestStatus.ISSUING.value, RequestStatus.ISSUED.value}),
    RequestStatus.ISSUED.value: frozenset(),
    RequestStatus.REJECTED.value: frozenset(),
    RequestStatus.CANCELED.value: frozenset(),
}


class Role(StrEnum):
    SALES_CONSULTANT = "sales_consultant"
    FINANCE = "finance"
    ORG_ADMIN = "org_admin"
