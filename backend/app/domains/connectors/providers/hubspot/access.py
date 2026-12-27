"""Who may read HubSpot records.

HubSpot's view permission (everything, team, owned, none) cannot be read through the API, so
neither the owner nor a team member is certain to see a record. Super admins see every record,
so they are the only readers. They are one group: a change of admins touches no item.
"""

from __future__ import annotations

from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

SUPER_ADMINS = "super_admins"


def record_access() -> ItemAccess:
    return ItemAccess.restricted([AccessPrincipal.group(SUPER_ADMINS)])


def active_super_admins(
    settings_users: list[dict[str, Any]], crm_users: list[dict[str, Any]]
) -> list[AccessPrincipal]:
    """Super admins that a user record shows as not deactivated.

    The provisioning list also returns deactivated users and has no status. A person without
    a user record, or a record without the ``hs_deactivated`` field, gets no access.
    """
    active: set[str] = set()
    for record in crm_users:
        properties = record.get("properties") or {}
        if "hs_deactivated" not in properties:
            continue
        if str(properties["hs_deactivated"] or "").lower() == "true":
            continue
        if user_id := str(properties.get("hs_internal_user_id") or ""):
            active.add(user_id)
    members: list[AccessPrincipal] = []
    for user in settings_users:
        user_id = str(user.get("id") or "")
        if user.get("superAdmin") is True and user_id in active:
            members.append(AccessPrincipal.user(user_id, str(user.get("email") or "") or None))
    return sorted(members, key=lambda member: member.provider_id)
