"""Pure functions: Google Drive permissions to ``ItemAccess``.

Only what Google documents as access to the content counts. A link that opens for whoever has it
(``anyone`` or a domain without ``allowFileDiscovery``) names nobody, so it gives nothing.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

_READ_ROLES = frozenset({"owner", "organizer", "fileOrganizer", "writer", "commenter", "reader"})
# These open a folder with limited access without being added to it.
_ALWAYS_IN = frozenset({"owner", "organizer"})
_ADDRESS = re.compile(r"[^\s@|]{1,190}@[a-z0-9.-]{1,190}")
_DOMAIN = re.compile(r"[a-z0-9.-]{1,190}")
_DOMAIN_PREFIX = "domain:"
_MAX_ID = 255


def address(value: object) -> str | None:
    text = value.strip().lower() if isinstance(value, str) else ""
    return text if _ADDRESS.fullmatch(text) else None


def domain_of(email: str) -> str:
    return email.rpartition("@")[2]


def person(email: str) -> AccessPrincipal | None:
    """Drive and the Directory have other ids for the same person, so the address is the id: a
    person who is named and also in a group stays one person."""
    return AccessPrincipal.user(email, email) if len(email) <= _MAX_ID else None


def _details(row: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    entries = row.get("permissionDetails")
    entries = entries if isinstance(entries, list) else []
    return [entry for entry in entries if isinstance(entry, dict)]


def _opens_content(row: Mapping[str, Any]) -> bool:
    if row.get("role") not in _READ_ROLES or row.get("deleted"):
        return False
    # A view shows the published copy or the name of a folder, not the content. When access with
    # an end is over is not in the change log for certain, so it does not count at all.
    if row.get("view") or row.get("expirationTime"):
        return False
    if row.get("inheritedPermissionsDisabled") and row["role"] not in _ALWAYS_IN:
        return any(entry.get("inherited") is False for entry in _details(row))
    return True


def _is_member(row: Mapping[str, Any]) -> bool:
    return any(entry.get("permissionType") == "member" for entry in _details(row))


def _reader(row: Mapping[str, Any], domain: str | None) -> AccessPrincipal | None:
    kind, email = row.get("type"), address(row.get("emailAddress"))
    if kind == "user":
        number = str(row.get("id") or "").strip()
        if not number or len(number) > _MAX_ID:
            return None
        if domain and (email is None or domain_of(email) != domain):
            return None
        return person(email) if email else AccessPrincipal.user(number, None)
    if kind == "group" and email:
        name = group_id(email, domain)
        return AccessPrincipal.group(name) if len(name) <= _MAX_ID else None
    if kind == "domain" and row.get("allowFileDiscovery") is True:
        name = str(row.get("domain") or "").strip().lower()
        if _DOMAIN.fullmatch(name) and domain in (None, name):
            return AccessPrincipal.group(f"{_DOMAIN_PREFIX}{name}")
    return None


def item_access(
    rows: Sequence[Any] | None, *, members_only: bool = False, domain: str | None = None
) -> ItemAccess:
    """Who may read the content. ``rows`` is None when Google did not show the permissions.

    ``members_only`` and ``domain`` are the restrictions of the shared drive: they win over the
    sharing of a single file, which stays in the list without any effect.
    """
    if not rows:
        return ItemAccess.unknown()
    counting = [row for row in rows if isinstance(row, dict) and _opens_content(row)]
    if members_only:
        counting = [row for row in counting if _is_member(row)]
    elif domain is None and any(
        row.get("type") == "anyone" and row.get("allowFileDiscovery") is True for row in counting
    ):
        # Everybody on the web can find it, without a sign-in.
        return ItemAccess.public()
    return ItemAccess.restricted(
        reader for row in counting if (reader := _reader(row, domain)) is not None
    )


def group_id(email: str, domain: str | None) -> str:
    """The id of a group: its address, and the only domain whose members count, if there is one."""
    return f"{domain}|{email}" if domain else email


def split_group_id(value: str) -> tuple[str, str | None, bool]:
    """``(address or domain, only domain that counts, is a whole domain)``."""
    if value.startswith(_DOMAIN_PREFIX):
        return value.removeprefix(_DOMAIN_PREFIX), None, True
    domain, mark, email = value.partition("|")
    return (email, domain, False) if mark else (value, None, False)
