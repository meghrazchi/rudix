"""SCIM 2.0 PATCH interpretation for Users (R09-10, 0.9.0).

Turns ``Operations`` into a :class:`ScimUserChanges` without touching the database. ``op`` is
case-insensitive (``add``, ``replace``, ``remove``; Microsoft Entra ID sends ``Replace``), and
booleans may arrive as the strings ``"True"``/``"False"``. Stored paths: ``active``,
``displayName``, ``name.givenName``, ``name.familyName``, ``userName``, ``externalId``,
``emails[type eq "work"].value``; an operation without a path carries a dict of the same
attributes. Standard attributes Rudix does not store (title, phone numbers, addresses, the
enterprise extension, ...) are accepted and ignored so default IdP mappings keep working; any
other path raises :class:`ScimPatchError` (``invalidPath``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_EXTENSION_PREFIX = "urn:ietf:params:scim:schemas:extension:"
_CORE_PREFIX = "urn:ietf:params:scim:schemas:core:2.0:user:"
_WORK_EMAIL_RE = re.compile(r'^emails\[\s*type\s+eq\s+"work"\s*\]\.value$', re.IGNORECASE)
_EMAILS_FILTER_RE = re.compile(r"^emails\[.*\](\.value)?$", re.IGNORECASE)
# Standard User attributes that are accepted but not stored.
_IGNORED_ROOTS = frozenset(
    {
        "title",
        "preferredlanguage",
        "locale",
        "timezone",
        "nickname",
        "profileurl",
        "usertype",
        "phonenumbers",
        "addresses",
        "ims",
        "photos",
        "entitlements",
        "roles",
        "x509certificates",
        "name.formatted",
        "name.middlename",
        "name.honorificprefix",
        "name.honorificsuffix",
    }
)
_REMOVABLE = frozenset({"displayname", "name.givenname", "name.familyname", "externalid"})


class ScimPatchError(ValueError):
    """A PATCH operation cannot be applied; ``scim_type`` is the RFC 7644 ``scimType``."""

    def __init__(self, scim_type: str, detail: str) -> None:
        super().__init__(detail)
        self.scim_type = scim_type
        self.detail = detail


_UNSET: Any = object()


@dataclass
class ScimUserChanges:
    """Requested changes; attributes left at ``_UNSET`` are not changed."""

    active: Any = _UNSET
    display_name: Any = _UNSET
    given_name: Any = _UNSET
    family_name: Any = _UNSET
    email: Any = _UNSET
    external_id: Any = _UNSET
    ignored: list[str] = field(default_factory=list)

    def is_set(self, name: str) -> bool:
        return getattr(self, name) is not _UNSET


def parse_bool(value: Any) -> bool:
    """SCIM boolean: a JSON boolean or the strings ``true``/``false`` in any case."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
        return value.strip().lower() == "true"
    raise ScimPatchError("invalidValue", "active must be a boolean")


def _string_or_none(value: Any, attribute: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str | int | float) and not isinstance(value, bool):
        text = str(value).strip()
        return text or None
    raise ScimPatchError("invalidValue", f"{attribute} must be a string")


def _work_email(value: Any) -> str | None:
    """The work (or primary, or first) address of an ``emails`` list."""
    if isinstance(value, str):
        return value
    if not isinstance(value, list) or not value:
        raise ScimPatchError("invalidValue", "emails must be a list of addresses")
    entries = [e for e in value if isinstance(e, dict) and e.get("value")]
    if not entries:
        raise ScimPatchError("invalidValue", "emails must contain a value")
    for preferred in (
        lambda e: str(e.get("type", "")).lower() == "work",
        lambda e: e.get("primary") in (True, "true", "True"),
    ):
        for entry in entries:
            if preferred(entry):
                return str(entry["value"])
    return str(entries[0]["value"])


def _normalise_path(path: str) -> str:
    cleaned = path.strip()
    lowered = cleaned.lower()
    if lowered.startswith(_CORE_PREFIX):
        cleaned = cleaned[len(_CORE_PREFIX) :]
    return cleaned


def _apply(changes: ScimUserChanges, path: str, value: Any, *, remove: bool) -> None:
    key = _normalise_path(path)
    lowered = key.lower()
    if lowered.startswith(_EXTENSION_PREFIX):
        changes.ignored.append(key)
        return
    root = lowered.split("[", 1)[0]
    if lowered in _IGNORED_ROOTS or root.split(".", 1)[0] in _IGNORED_ROOTS:
        changes.ignored.append(key)
        return
    if remove:
        if lowered not in _REMOVABLE:
            raise ScimPatchError("mutability", f"{key} cannot be removed")
        value = None
    if lowered == "active":
        changes.active = parse_bool(value)
    elif lowered == "displayname":
        changes.display_name = _string_or_none(value, "displayName")
    elif lowered == "name.givenname":
        changes.given_name = _string_or_none(value, "name.givenName")
    elif lowered == "name.familyname":
        changes.family_name = _string_or_none(value, "name.familyName")
    elif lowered == "username" or _WORK_EMAIL_RE.match(key):
        changes.email = _string_or_none(value, key)
    elif lowered == "emails":
        changes.email = _work_email(value)
    elif _EMAILS_FILTER_RE.match(key):
        raise ScimPatchError("invalidPath", f"unsupported path {key}")
    elif lowered == "externalid":
        changes.external_id = _string_or_none(value, "externalId")
    elif lowered == "name":
        if not isinstance(value, dict):
            raise ScimPatchError("invalidValue", "name must be an object")
        for sub_key, sub_value in value.items():
            _apply(changes, f"name.{sub_key}", sub_value, remove=False)
    else:
        raise ScimPatchError("invalidPath", f"unsupported path {key}")


def interpret_patch(operations: list[Any]) -> ScimUserChanges:
    """Fold PATCH operations into one set of changes (later operations win)."""
    if not isinstance(operations, list) or not operations:
        raise ScimPatchError("invalidSyntax", "Operations must be a non-empty list")
    changes = ScimUserChanges()
    for operation in operations:
        if not isinstance(operation, dict):
            raise ScimPatchError("invalidSyntax", "each operation must be an object")
        op_name = str(operation.get("op", "")).strip().lower()
        if op_name not in {"add", "replace", "remove"}:
            raise ScimPatchError("invalidSyntax", "op must be add, replace, or remove")
        path = operation.get("path")
        value = operation.get("value")
        if path is not None and not isinstance(path, str):
            raise ScimPatchError("invalidPath", "path must be a string")
        if path:
            _apply(changes, path, value, remove=op_name == "remove")
            continue
        if op_name == "remove":
            raise ScimPatchError("noTarget", "remove needs a path")
        if not isinstance(value, dict):
            raise ScimPatchError("invalidValue", "an operation without a path needs an object")
        for key, item in value.items():
            if key in {"schemas", "id", "meta"}:
                continue
            _apply(changes, str(key), item, remove=False)
    return changes


def compose_display_name(current: str | None, changes: ScimUserChanges) -> tuple[bool, str | None]:
    """``(changed, display_name)`` after the PATCH; name parts fill in when no displayName."""
    if changes.is_set("display_name"):
        return True, changes.display_name
    if not (changes.is_set("given_name") or changes.is_set("family_name")):
        return False, current
    parts = (current or "").split(" ", 1)
    given = changes.given_name if changes.is_set("given_name") else (parts[0] or None)
    family = (
        changes.family_name
        if changes.is_set("family_name")
        else (parts[1] if len(parts) > 1 else None)
    )
    composed = " ".join(p for p in (given, family) if p) or None
    return True, composed


__all__ = [
    "ScimPatchError",
    "ScimUserChanges",
    "compose_display_name",
    "interpret_patch",
    "parse_bool",
]
