"""SCIM 2.0 ``filter`` parsing for ``GET /Users`` (R09-10, 0.9.0).

Supported (attribute names and the operator are case-insensitive, as RFC 7644 3.4.2.2 says):

- ``userName eq "..."``
- ``externalId eq "..."``
- ``emails.value eq "..."``
- ``emails[type eq "work"].value eq "..."``

An attribute may carry the core schema prefix (``urn:ietf:params:scim:schemas:core:2.0:User:``).
Anything else raises :class:`ScimFilterError`, which the route answers as ``400`` with
``scimType: invalidFilter``; an unsupported filter never falls back to listing every user.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

FilterAttribute = Literal["userName", "externalId", "email"]

_CORE_PREFIX = "urn:ietf:params:scim:schemas:core:2.0:user:"
_MAX_FILTER_LENGTH = 1024
_FILTER_RE = re.compile(
    r"""^\s*
    (?P<attr>[A-Za-z0-9:._\-]+(?:\[\s*type\s+eq\s+"(?P<type>[^"]*)"\s*\]\.value)?)
    \s+(?P<op>[A-Za-z]{2})\s+
    "(?P<value>(?:[^"\\]|\\.)*)"
    \s*$""",
    re.VERBOSE | re.IGNORECASE,
)


class ScimFilterError(ValueError):
    """The filter is malformed or uses an attribute or operator that is not supported."""


@dataclass(frozen=True)
class ScimFilter:
    attribute: FilterAttribute
    value: str


def _unescape(value: str) -> str:
    return re.sub(r"\\(.)", r"\1", value)


def _attribute(raw: str, email_type: str | None) -> FilterAttribute:
    name = raw.lower()
    if name.startswith(_CORE_PREFIX):
        name = name[len(_CORE_PREFIX) :]
    if email_type is not None:
        if email_type.lower() == "work" and name == "emails":
            return "email"
        raise ScimFilterError("unsupported filter attribute")
    if name == "username":
        return "userName"
    if name == "externalid":
        return "externalId"
    if name == "emails.value":
        return "email"
    raise ScimFilterError("unsupported filter attribute")


def parse_filter(expression: str | None) -> ScimFilter | None:
    """Parse a filter expression; ``None`` for no filter, :class:`ScimFilterError` otherwise."""
    if expression is None or not expression.strip():
        return None
    if len(expression) > _MAX_FILTER_LENGTH:
        raise ScimFilterError("filter is too long")
    match = _FILTER_RE.match(expression)
    if match is None:
        raise ScimFilterError("unsupported filter expression")
    if match.group("op").lower() != "eq":
        raise ScimFilterError("unsupported filter operator")
    attribute = _attribute(match.group("attr").split("[", 1)[0], match.group("type"))
    return ScimFilter(attribute=attribute, value=_unescape(match.group("value")))


__all__ = ["FilterAttribute", "ScimFilter", "ScimFilterError", "parse_filter"]
