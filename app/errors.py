"""Domain errors mapped onto HTTP status codes by the API layer."""

from __future__ import annotations


class DomainError(Exception):
    """Base class for a business rule violation with a stable machine code."""

    status_code = 400
    code = "DOMAIN_ERROR"

    def __init__(self, message: str, **details: object) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class Unauthenticated(DomainError):
    status_code = 401
    code = "UNAUTHENTICATED"


class Forbidden(DomainError):
    status_code = 403
    code = "FORBIDDEN"


class NotFound(DomainError):
    status_code = 404
    code = "NOT_FOUND"


class Conflict(DomainError):
    """Installment already invoicing/invoiced, or an idempotency clash."""

    status_code = 409
    code = "CONFLICT"


class ValidationFailed(DomainError):
    status_code = 422
    code = "VALIDATION_FAILED"


class DepositNotInvoiceable(ValidationFailed):
    code = "DEPOSIT_NOT_INVOICEABLE"


class BillingProfileIncomplete(ValidationFailed):
    code = "BILLING_PROFILE_INCOMPLETE"


class PaymentNotSettled(ValidationFailed):
    code = "PAYMENT_NOT_SETTLED"


class InstallmentNotSelectable(ValidationFailed):
    code = "INSTALLMENT_NOT_SELECTABLE"


class TimingModeMismatch(ValidationFailed):
    code = "TIMING_MODE_MISMATCH"


class InvalidStateTransition(Conflict):
    code = "INVALID_STATE_TRANSITION"


class AdapterFailure(Exception):
    """Raised by an invoice adapter when the upstream refuses the document."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
