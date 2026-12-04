"""ASGI application entry point."""

from __future__ import annotations

from fastapi import FastAPI

from app.api import domain_error_handler, router
from app.errors import DomainError

app = FastAPI(
    title="Membership space finance - invoice requests",
    version="1.0.0",
    description="Invoice application flow: instalment selection, finance review, issuance write-back.",
)
app.include_router(router)
app.add_exception_handler(DomainError, domain_error_handler)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    """Liveness probe; intentionally does not touch the database."""

    return {"status": "ok"}
