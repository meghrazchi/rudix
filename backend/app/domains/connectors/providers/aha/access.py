"""Aha! permissions to ``ItemAccess``. Pure functions.

A record belongs to one workspace; the people with a role in that workspace may read it. Aha!
does not say in its API whether a document is restricted, so documents are ``unknown``.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from typing import Any

from app.domains.connectors.providers.aha.registration import WORKSPACE_PATTERN
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

GROUP_PREFIX = "workspace:"
# Owner, contributor, developer, reviewer, viewer. Any other value gives nothing.
ROLES = frozenset({20, 30, 35, 40, 50})


def as_id(value: object) -> str | None:
    """Aha! writes ids as numbers or as digits in text."""
    if type(value) is int:
        value = str(value)
    if isinstance(value, str) and re.fullmatch(WORKSPACE_PATTERN, value):
        return value
    return None


def record_access(kind: str, workspace: str | None) -> ItemAccess:
    if kind == "page" or workspace is None:
        return ItemAccess.unknown()
    return ItemAccess.restricted([AccessPrincipal.group(f"{GROUP_PREFIX}{workspace}")])


def member(row: Mapping[str, Any], enabled: Collection[str]) -> AccessPrincipal | None:
    """A person of a workspace user list, when the account says the user is enabled."""
    role, user = row.get("role"), row.get("user")
    if type(role) is not int or role not in ROLES or not isinstance(user, Mapping):
        return None
    user_id = as_id(user.get("id"))
    if user_id is None or user_id not in enabled:
        return None
    email = user.get("email")
    return AccessPrincipal.user(
        user_id, email if isinstance(email, str) and len(email) <= 320 else None
    )
