"""Who can read a thread: the members of its team. No I/O.

A standard channel is open to every member of its team, guests included, and to nobody else.
That also holds for a public team: others in the tenant can join it, but until they do they
are not members, and Rudix users need not belong to the tenant at all. So no item is public.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers, ItemAccess


def thread_access(team_id: str) -> ItemAccess:
    return ItemAccess.restricted([AccessPrincipal.group(team_id)])


def verified_domains(organization: dict[str, Any]) -> frozenset[str]:
    domains = organization.get("verifiedDomains")
    names = [d.get("name") for d in domains or [] if isinstance(d, dict)]
    return frozenset(str(name).strip().lower() for name in names if name)


def _verified_email(
    member: dict[str, Any], *, tenant_id: str, domains: frozenset[str]
) -> str | None:
    """The member's address, only when the customer's own tenant vouches for it.

    The address of a guest is what the inviter typed or an admin edited; Graph does not say
    that the guest owns it. An address counts only for a non-guest of this tenant and only in
    a domain the tenant has proven to own. Everyone else is listed without an address.
    """
    roles = member.get("roles")
    if not isinstance(roles, list) or any(str(role).lower() == "guest" for role in roles):
        return None
    if str(member.get("tenantId") or "").lower() != tenant_id:
        return None
    email = str(member.get("email") or "").strip().lower()
    name, _, domain = email.rpartition("@")
    return email if name and domain in domains else None


def team_members(
    team_id: str, members: Iterable[dict[str, Any]], *, organization: dict[str, Any]
) -> GroupMembers:
    tenant_id = str(organization.get("id") or "-").lower()
    domains = verified_domains(organization)
    people: dict[str, AccessPrincipal] = {}
    for member in members:
        user_id = str(member.get("userId") or "").strip()
        if user_id:
            email = _verified_email(member, tenant_id=tenant_id, domains=domains)
            people[user_id] = AccessPrincipal.user(user_id, email)
    return GroupMembers(group_id=team_id, members=tuple(people[key] for key in sorted(people)))
