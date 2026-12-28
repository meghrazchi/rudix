"""Who can open a file or folder, from the permissions Microsoft Graph lists for it. No I/O.

Only what is proven counts. A person is a reader by Microsoft Entra object id. A group is one
when its login name says that the whole group is meant. The members of a SharePoint site group
cannot be read through Graph, so such a group is listed and has nobody in it. A sharing link
for the organization or for anyone opens the file only for people who were sent the link: it
gives access to nobody here. No item is ever public.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess, ItemAccessMode

_READ_ROLES = frozenset({"read", "write", "owner"})
_NO_END = "0001-01-01"
# SharePoint's own groups exist only inside a site, and Graph does not list who is in them.
SITE_GROUP = "site-group:"
_MAX_ID_LENGTH = 255


class _MalformedError(ValueError):
    """The answer does not have the documented form."""


def item_access(permissions: Sequence[Any], *, drive_id: str) -> ItemAccess:
    """The readers. Every file has an owner, so an empty list means that Graph did not tell."""
    if not permissions:
        return ItemAccess.unknown()
    try:
        return ItemAccess.restricted(
            reader for entry in permissions for reader in _readers(entry, drive_id)
        )
    except _MalformedError:
        return ItemAccess.unknown()


def digest(access: ItemAccess) -> str | None:
    """Short mark to notice other readers; None when they are not known."""
    if access.mode is not ItemAccessMode.restricted:
        return None
    readers = [[reader.kind.value, reader.provider_id] for reader in access.readers]
    return hashlib.sha256(json.dumps(sorted(readers)).encode()).hexdigest()[:20]


def _mapping(value: Any) -> Mapping[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise _MalformedError
    return value


def _readers(entry: Any, drive_id: str) -> Iterator[AccessPrincipal]:
    permission = _mapping(entry)
    roles = permission.get("roles")
    if not isinstance(roles, list):
        raise _MalformedError
    ends = str(permission.get("expirationDateTime") or _NO_END)
    if not _READ_ROLES.intersection(map(str, roles)) or not ends.startswith(_NO_END):
        # A grant with an end would stay in Rudix after it ended.
        return
    link = permission.get("link")
    if link is None:
        yield from _identity(permission.get("grantedToV2"), drive_id)
        return
    shared = _mapping(link)
    named = shared.get("scope") == "users"
    if not named or shared.get("preventsDownload") or permission.get("hasPassword"):
        return
    people = permission.get("grantedToIdentitiesV2")
    if not isinstance(people, list):
        raise _MalformedError
    for identity in people:
        yield from _identity(identity, drive_id)


def _identity(value: Any, drive_id: str) -> Iterator[AccessPrincipal]:
    """One identity can name the same reader in several forms."""
    identity = _mapping(value)
    user, group = _mapping(identity.get("user")), _mapping(identity.get("group"))
    logins = {
        str(_mapping(identity.get(name)).get("loginName") or "").strip().lower()
        for name in ("user", "siteUser", "group", "siteGroup")
    } - {""}
    user_id, group_id = _entra_id(user), _entra_id(group)
    if user_id and all(login.startswith("i:0") for login in logins):
        yield AccessPrincipal.user(user_id)
    # A login name that ends in another way, such as "_o", means only a part of the group.
    if group_id and logins and all(login.endswith(f"|{group_id.lower()}") for login in logins):
        yield AccessPrincipal.group(group_id)
    for name in ("siteGroup", "sharePointGroup"):
        site_group = str(_mapping(identity.get(name)).get("id") or "").strip()
        principal = f"{SITE_GROUP}{drive_id}:{site_group}"
        if site_group and len(principal) <= _MAX_ID_LENGTH:
            yield AccessPrincipal.group(principal)


def _entra_id(identity: Mapping[str, Any]) -> str:
    found = str(identity.get("id") or "").strip()
    return found if len(found) <= _MAX_ID_LENGTH else ""
