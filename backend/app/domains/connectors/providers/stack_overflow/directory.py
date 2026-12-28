"""The people of the team: its members group, and the check that addresses are visible."""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.stack_overflow.access import shows_addresses
from app.domains.connectors.providers.stack_overflow.client import (
    StackClient,
    StackNotFoundError,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

MAX_USER_PAGES = 500
_NOT_ADMIN = (
    "Only administrators see the e-mail addresses of members. Use a token of an administrator."
)


async def _own_id(client: StackClient) -> int:
    try:
        me = await client.record("/users/me")
    except StackNotFoundError as exc:
        raise ConnectorPermissionError(
            "The team was not found. Check the team address and the token."
        ) from exc
    number: int = me["id"]
    return number


async def require_admin(client: StackClient) -> None:
    """Without the addresses of members nobody could be matched, so this fails early."""
    own = await _own_id(client)
    page = await client.page("/users", 1)
    if not shows_addresses(page.rows, own):
        raise ConnectorPermissionError(_NOT_ADMIN)


async def read_users(client: StackClient) -> list[dict[str, Any]]:
    own = await _own_id(client)
    rows: list[dict[str, Any]] = []
    for number in range(1, MAX_USER_PAGES + 1):
        page = await client.page("/users", number)
        rows += page.rows
        if not page.more:
            if not rows:
                raise ConnectorProviderUnavailableError("Stack Overflow lists no members.")
            if not shows_addresses(rows, own):
                raise ConnectorPermissionError(_NOT_ADMIN)
            return rows
    raise ConnectorProviderUnavailableError("The team has too many members.")
