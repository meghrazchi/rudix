"""The listing: one kind after the other, one provider page per cursor step.

A full pass and a delta list everything. The delta then asks for a full pass, which removes what
is gone, so no time filter can leave a change behind.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any

from app.core.logging import get_logger
from app.domains.connectors.providers.shortcut.client import (
    PAGE_SIZE,
    ShortcutClient,
    ShortcutDeniedError,
    ShortcutRefusedError,
    ShortcutTooLargeError,
)
from app.domains.connectors.providers.shortcut.config import PATHS, Settings
from app.domains.connectors.providers.shortcut.normalizer import Scope, to_item
from app.domains.connectors.providers.shortcut.workspace import Workspace
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

# Lists asked for in one call while none of them has an item.
MAX_CALLS = 10
_logger = get_logger("connectors.shortcut")


@dataclass(frozen=True)
class State:
    """Where the listing is; ``owner`` ties it to the workspace, the settings, and the mode."""

    owner: str
    kind: int = 0
    cursor: str | None = None
    limit: int = PAGE_SIZE
    # A cursor was refused once and its list started again.
    again: bool = False
    # At least one list could be read.
    read: bool = False

    @classmethod
    def load(cls, value: dict[str, Any], owner: str, limit: int) -> State:
        """A cursor of another workspace, setting, or mode starts over."""
        if value.get("owner") != owner:
            return cls(owner, limit=limit)
        return cls(**value)

    def following(self, read: bool) -> State:
        """The start of the next kind."""
        return State(self.owner, self.kind + 1, limit=self.limit, read=self.read or read)


def _query(kind: str, settings: Settings, limit: int) -> dict[str, str]:
    query = {"limit": str(limit)}
    if kind == "story":
        query |= {"order_by": "created_at", "order_dir": "asc"}
    if kind != "iteration":
        archived = "include_archived" if settings.include_archived else "exclude_archived"
        query["filter"] = archived
    return query


async def walk(
    client: ShortcutClient,
    workspace: Workspace,
    settings: Settings,
    scope: Scope,
    mode: str,
    cursor: dict[str, Any],
    page_size: int,
) -> tuple[list[NormalizedExternalItem], dict[str, Any] | None]:
    """The next items and the cursor after them; no cursor at the end."""
    owner = f"{mode}:{workspace.id}:{settings.fingerprint()}"
    state = State.load(cursor, owner, max(1, min(page_size, PAGE_SIZE)))
    kinds = settings.kinds()
    for _ in range(MAX_CALLS):
        kind = kinds[state.kind]
        items: list[NormalizedExternalItem] = []
        try:
            rows, after = await client.page(
                f"{workspace.slug}/{PATHS[kind]}",
                _query(kind, settings, state.limit),
                state.cursor,
            )
        except ShortcutTooLargeError:
            if state.limit > 1:
                # The limit is part of the cursor, so the list starts again in smaller pages.
                state = replace(state, cursor=None, limit=state.limit // 4 or 1)
                continue
            state = _left_out(state, kind, "too_large")
        except (ShortcutDeniedError, ShortcutRefusedError) as exc:
            if state.cursor and not state.again:
                state = replace(state, cursor=None, again=True)
                continue
            state = _left_out(state, kind, type(exc).__name__)
        else:
            if rows and not any("name" in row for row in rows):
                # The API is a beta: a changed shape must not empty the stored texts.
                raise ConnectorProviderUnavailableError("Shortcut sent a list in an unknown shape.")
            items = [item for row in rows if (item := to_item(kind, row, workspace, scope))]
            if after is None:
                state = state.following(True)
            else:
                state = replace(state, cursor=after, read=True)
        if state.kind >= len(kinds):
            if not state.read:
                raise ConnectorPermissionError(
                    "Shortcut let the API token read nothing. Check the token and its member."
                )
            return items, None
        if items:
            break
    return items, asdict(state)


def _left_out(state: State, kind: str, reason: str) -> State:
    _logger.warning("connector.shortcut.list_left_out", kind=kind, reason=reason)
    return state.following(False)
