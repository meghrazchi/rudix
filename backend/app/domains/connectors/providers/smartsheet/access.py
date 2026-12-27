"""Smartsheet shares to ``ItemAccess``. Pure functions.

A sheet is read by the people and groups it, or its workspace, is shared with; nobody else, so
it is never public. That holds for published sheets too: a published address adds no readers.
People outside the account are named like everyone else.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess


def _number(value: Any) -> str | None:
    return str(value) if isinstance(value, int) and not isinstance(value, bool) else None


def _address(value: Any) -> str | None:
    return value if isinstance(value, str) and "@" in value and len(value) <= 255 else None


def reader(share: Mapping[str, Any]) -> AccessPrincipal | None:
    """One share; None when it does not say clearly whom it is for."""
    kind = share.get("type")
    if kind == "GROUP":
        group = _number(share.get("groupId"))
        return AccessPrincipal.group(group) if group else None
    if kind != "USER":
        return None
    email = _address(share.get("email"))
    person = _number(share.get("userId"))
    if person is None:
        # An invitation by address: only the owner of that address may open the sheet.
        return AccessPrincipal.user(f"email:{email.lower()}"[:255], email) if email else None
    return AccessPrincipal.user(person, email)


def sheet_access(shares: Iterable[Mapping[str, Any]]) -> ItemAccess:
    """Readers of the sheet; an unclear share only leaves that reader out."""
    return ItemAccess.restricted(found for share in shares if (found := reader(share)))


def member(entry: Mapping[str, Any]) -> AccessPrincipal | None:
    person = _number(entry.get("id"))
    return AccessPrincipal.user(person, _address(entry.get("email"))) if person else None
