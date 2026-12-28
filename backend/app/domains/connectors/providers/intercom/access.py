"""Intercom visibility to ``ItemAccess``. Pure functions.

Intercom's documentation says that every teammate of a workspace can view all content in
Knowledge. So a published article is readable by everybody or by the teammates. Customers of the
workspace are external people: they are never readers.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers, ItemAccess

TEAMMATES = "teammates"
EVERYONE = "everyone"
_LIMITED = frozenset(
    {"all_users", "all_visitors", "all_leads", "all_visitors_and_leads", "restricted"}
)


def teammates_only() -> ItemAccess:
    return ItemAccess.restricted([AccessPrincipal.group(TEAMMATES)])


def live_addresses(help_centers: Collection[Mapping[str, Any]]) -> tuple[str, ...]:
    """The addresses of the help centers that are switched on, each with a slash at the end."""
    return tuple(
        f"{str(center['url']).rstrip('/')}/"
        for center in help_centers
        if center.get("website_turned_on") is True and center.get("url")
    )


def article_access(article: Mapping[str, Any], live: Collection[str]) -> ItemAccess:
    """Public only for ``everyone`` in a help center that is online; no value stays unknown."""
    audience = article.get("help_center_audience")
    if audience == EVERYONE:
        url = str(article.get("url") or "")
        return ItemAccess.public() if url.startswith(tuple(live)) else teammates_only()
    return teammates_only() if audience in _LIMITED else ItemAccess.unknown()


def conversation_access(conversation: Mapping[str, Any]) -> ItemAccess:
    """The assigned teammate can always open a conversation. Who else can depends on a setting
    of each teammate that the API does not show, so nobody else is named."""
    assignee = conversation.get("admin_assignee_id")
    if type(assignee) is not int or assignee <= 0:
        return ItemAccess.unknown()
    return ItemAccess.restricted([AccessPrincipal.user(str(assignee))])


def teammate_group(
    admins: Collection[Mapping[str, Any]], connected: Mapping[str, Any]
) -> GroupMembers:
    """All teammates. Intercom tells only for the connected one whether the address is verified
    and warns about the others, so only that address is given."""
    email = connected.get("email")
    verified = connected.get("email_verified") is True and isinstance(email, str)
    own = str(connected.get("id")) if verified and len(str(email)) <= 320 else None
    ids = sorted({str(admin["id"]) for admin in admins if admin.get("id")})
    return GroupMembers(
        group_id=TEAMMATES,
        members=tuple(AccessPrincipal.user(i, email if i == own else None) for i in ids),
    )
