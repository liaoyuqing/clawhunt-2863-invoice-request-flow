"""S2-IAM stand-in used by this delivery.

The real identity/role service is another work order; until it is wired in,
the caller identity arrives in three request headers and is validated here.
Swap `resolve_actor` for a real token introspection call at the integration
point described in the README (section "Integration points").
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import Header

from app.enums import Role
from app.errors import Forbidden, Unauthenticated

_KNOWN_ROLES = {r.value for r in Role}


@dataclass(frozen=True)
class Actor:
    """Authenticated caller: who, in which tenant and site, with which role."""

    actor_id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    role: str
    company_ids: frozenset[uuid.UUID] = frozenset()

    def has_role(self, *roles: str) -> bool:
        return self.role in roles

    @property
    def is_finance(self) -> bool:
        return self.role in {Role.FINANCE.value, Role.ORG_ADMIN.value}


def _parse_uuid(raw: str | None, field: str) -> uuid.UUID:
    if not raw:
        raise Unauthenticated(f"missing header: {field}")
    try:
        return uuid.UUID(str(raw).strip())
    except (ValueError, AttributeError, TypeError) as exc:
        raise Unauthenticated(f"invalid uuid in header: {field}") from exc


async def resolve_actor(
    x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    x_actor_role: str | None = Header(default=None, alias="X-Actor-Role"),
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
    x_site_id: str | None = Header(default=None, alias="X-Site-Id"),
) -> Actor:
    """Resolve the caller from the IAM stub headers.

    Raises 401 when a header is missing/malformed and 403 when the role is not
    one this service knows about.
    """

    actor_id = _parse_uuid(x_actor_id, "X-Actor-Id")
    org_id = _parse_uuid(x_org_id, "X-Org-Id")
    site_id = _parse_uuid(x_site_id, "X-Site-Id")
    role = (x_actor_role or "").strip().lower()
    if role not in _KNOWN_ROLES:
        raise Forbidden(f"unknown role: {role or '<empty>'}")
    return Actor(actor_id=actor_id, org_id=org_id, site_id=site_id, role=role)


def require_finance(actor: Actor) -> None:
    """Only finance (and org admin, which inherits finance duties) may review."""

    if not actor.is_finance:
        raise Forbidden("only finance may review an invoice request")


def require_creator(actor: Actor) -> None:
    """A sales consultant or finance may create; nobody else."""

    if actor.role not in {
        Role.SALES_CONSULTANT.value,
        Role.FINANCE.value,
        Role.ORG_ADMIN.value,
    }:
        raise Forbidden("role may not create invoice requests")
