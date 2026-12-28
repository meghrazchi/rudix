"""Reads one category with who may read it, and the list of categories to choose from."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.discourse.access import category_access
from app.domains.connectors.providers.discourse.client import CLOSED, DiscourseClient
from app.domains.connectors.providers.discourse.config import Account
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)


@dataclass(frozen=True)
class Category:
    number: int
    name: str
    access: ItemAccess


async def _anonymous(client: DiscourseClient, number: int) -> bool:
    """Whether a visitor without any account reads the category. Unclear means no."""
    try:
        data = await client.get(f"/c/{number}/show.json", anonymous=True)
    except (ConnectorContentError, ConnectorPermissionError):
        return False
    category = data.get("category")
    return isinstance(category, dict) and category.get("id") == number


async def read_category(client: DiscourseClient, account: Account, number: int) -> Category | None:
    """None when this category is deleted or refused. An unclear answer raises."""
    try:
        data = await client.get(f"/c/{number}/show.json")
    except CLOSED:
        return None
    row = data.get("category")
    if not isinstance(row, dict) or row.get("id") != number:
        raise ConnectorContentError("The category could not be read.")
    if "group_permissions" not in row:
        # Only who may edit the category is told its groups.
        raise ConnectorPermissionError(
            "Discourse does not show who may read a category. Make the key for an administrator."
        )
    public = row.get("read_restricted") is False and await _anonymous(client, number)
    access = category_access(account.site, row, anonymous=public)
    return Category(number, str(row.get("name") or "").strip() or f"Category {number}", access)


async def all_categories(client: DiscourseClient) -> list[tuple[int, str]]:
    """Id and full name of every category, subcategories after their parent."""
    data = await client.get("/site.json")
    rows: Any = data.get("categories")
    if not isinstance(rows, list):
        raise ConnectorPermissionError("Discourse shows no list of categories to this API key.")
    by_id = {row["id"]: row for row in rows if isinstance(row, dict) and type(row.get("id")) is int}

    def name(number: int) -> str:
        parts: list[str] = []
        current: Any = number
        while current in by_id and len(parts) < 5:
            row = by_id[current]
            parts.insert(0, str(row.get("name") or "").strip() or f"Category {current}")
            current = row.get("parent_category_id")
        return " / ".join(parts)

    return sorted(((number, name(number)) for number in by_id), key=lambda pair: pair[1].lower())
