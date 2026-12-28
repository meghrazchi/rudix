"""Who can open a doc, from its permission list. Pure functions.

Pages and tables of a doc have no narrower reading rights in the API (hidden pages can be shown
by every reader), so all of a doc's items have the doc's readers.

- A person is named by the address they were shared with.
- A Coda group is kept by id. The API lists no members of it, so it opens nothing in Rudix.
- A domain or a workspace is a group; its people are the members of the workspace.
- "Anyone with the link" and published docs add nobody.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.domains.connectors.providers.coda.config import ID_PATTERN, WORKSPACE_PATTERN
from app.domains.connectors.schemas.access import (
    AccessPrincipal,
    AccessPrincipalKind,
    ItemAccess,
)

READING = frozenset({"readonly", "comment", "write"})
DOMAIN_PATTERN = "[a-z0-9-]+(\\.[a-z0-9-]+)+"


def _principal(principal: Mapping[str, Any]) -> AccessPrincipal | None:
    kind = principal.get("type")
    if kind == "email":
        return person(principal.get("email"))
    if kind == "group":
        group = str(principal.get("groupId") or "")
        return AccessPrincipal.group(group) if re.fullmatch(ID_PATTERN, group) else None
    if kind == "domain":
        domain = str(principal.get("domain") or "").strip().lower()
        fits = len(domain) <= 200 and re.fullmatch(DOMAIN_PATTERN, domain)
        return AccessPrincipal.group(f"domain:{domain}") if fits else None
    if kind == "workspace":
        workspace = str(principal.get("workspaceId") or "")
        fits = re.fullmatch(WORKSPACE_PATTERN, workspace)
        return AccessPrincipal.group(f"workspace:{workspace}") if fits else None
    return None


def person(address: object) -> AccessPrincipal | None:
    email = str(address or "").strip().lower()
    if "@" not in email or len(email) > 255:
        return None
    return AccessPrincipal.user(email, email)


def doc_access(permissions: Sequence[Mapping[str, Any]], owner: object) -> ItemAccess:
    """Unknown when an entry cannot be understood as far as its principal and level.

    An entry with the level ``none`` takes access away. Rudix cannot subtract people from a
    group, so beside such an entry for anybody but "anyone with the link" no group counts.
    """
    granted: list[AccessPrincipal] = []
    denied: set[str] = set()
    somebody_denied = False
    for entry in permissions:
        principal = entry.get("principal")
        level = entry.get("access")
        if not isinstance(principal, Mapping) or not isinstance(level, str):
            return ItemAccess.unknown()
        found = _principal(principal)
        if level == "none":
            somebody_denied |= principal.get("type") != "anyone"
            if found is not None:
                denied.add(found.provider_id)
        elif level in READING and found is not None:
            granted.append(found)
    if (owning := person(owner)) is not None:
        granted.append(owning)
    return ItemAccess.restricted(
        reader
        for reader in granted
        if reader.provider_id not in denied
        and not (somebody_denied and reader.kind is AccessPrincipalKind.group)
    )
