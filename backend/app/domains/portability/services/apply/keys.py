"""Object key layout of an imported organization (R17-07).

The archive's own key says only how the object was named on the source. The target key is
rebuilt from the original suffix under the NEW organization (or the new user for avatars), so
an archive can never point a row at another tenant's object. Keys that do not follow the
known layouts are replaced by a placeholder that has no object behind it.
"""

from __future__ import annotations

import re
from typing import Final
from uuid import UUID

_DOCUMENT = re.compile(r"^(uploads|connectors|sample)/[0-9a-fA-F-]{36}/(.+)$")
_AVATAR = re.compile(r"^avatars/[0-9a-fA-F-]{36}/(.+)$")
EXTERNAL_PREFIXES: Final[tuple[str, ...]] = ("http://", "https://", "data:")
UNAVAILABLE_DIR: Final[str] = "imported-unavailable"
UNAVAILABLE_MESSAGE: Final[str] = "The file of this document was not available in the import."


def _clean(rest: str) -> bool:
    return not rest.startswith("/") and "\\" not in rest and ".." not in rest.split("/")


def is_external(key: str) -> bool:
    return key.startswith(EXTERNAL_PREFIXES)


def is_unavailable(key: str) -> bool:
    """True for the placeholder key (no object behind it)."""
    return f"/{UNAVAILABLE_DIR}/" in key


def document_key(old: str, new_org: UUID, row_id: str) -> str:
    """The key of a document object under the new organization.

    An external reference (``http``, ``https``, ``data:``) is never carried over: the import
    would otherwise keep a link that the platform would fetch or hand out for the new tenant.
    """
    match = _DOCUMENT.match(old)
    if is_external(old) or match is None or not _clean(match.group(2)):
        return f"uploads/{new_org}/{UNAVAILABLE_DIR}/{row_id}"
    return f"{match.group(1)}/{new_org}/{match.group(2)}"


def avatar_key(old: str | None, new_user: UUID) -> str | None:
    """The avatar key under the new user, or None when it cannot be carried over."""
    if not old or is_external(old):
        return old or None
    match = _AVATAR.match(old)
    if match is None or not _clean(match.group(1)):
        return None
    return f"avatars/{new_user}/{match.group(1)}"
