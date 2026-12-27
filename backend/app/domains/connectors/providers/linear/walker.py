"""One page of a sync: issues, then projects, then documents.

A cursor is ``{"config", "teams", "started_at", "kind", "after", "since"}``; ``kind`` is
``done`` between runs. It holds ids and times only, never text.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.domains.connectors.providers.linear.client import LinearClient
from app.domains.connectors.providers.linear.config import Settings
from app.domains.connectors.providers.linear.content import (
    ITEMS_PER_CALL,
    KINDS,
    changed_filter,
    chosen_filter,
    in_scope,
    load,
    load_by_id,
)
from app.domains.connectors.providers.linear.directory import visible_teams
from app.domains.connectors.providers.linear.normalizer import Document, Scope, timestamp
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

DONE = "done"
CHANGES_PER_CALL = 100
# Calls in a row that may bring only changes of teams nobody chose.
MAX_FOREIGN_CALLS = 5
# Repeated at the start of a delta: clocks differ, and lists may lag behind writes.
OVERLAP = timedelta(minutes=10)
# Linear empties its trash after 30 days; what was deleted before that can only be found by
# reading everything.
TRASH_DAYS = 29

Cursor = dict[str, Any]


class FullPassNeededError(Exception):
    """Changes alone cannot show everything that was removed."""


@dataclass
class Changes:
    documents: list[Document] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)
    cursor: Cursor = field(default_factory=dict)


class Walker:
    def __init__(
        self,
        client: LinearClient,
        settings: Settings,
        scope: Scope,
        *,
        page_size: int,
        now: datetime,
    ) -> None:
        self.client = client
        self.settings = settings
        self.scope = scope
        self.page_size = max(1, page_size)
        self.now = now
        self.kinds = [
            "issue",
            *(["project"] if settings.include_projects else []),
            *(["document"] if settings.include_documents else []),
            DONE,
        ]

    async def _teams(self) -> list[str]:
        teams = await visible_teams(self.client, self.settings.team_ids)
        if not teams:
            raise ConnectorPermissionError("None of the chosen Linear teams can be opened")
        return teams

    def _advance(self, state: Cursor, after: str | None) -> Cursor:
        rest = {key: value for key, value in state.items() if key != "after"}
        if after:
            return {**rest, "after": after}
        return {**rest, "kind": self.kinds[self.kinds.index(state["kind"]) + 1]}

    async def full_page(self, cursor: Mapping[str, Any]) -> tuple[list[Document], Cursor]:
        state = dict(cursor)
        if not state:
            state = {
                "config": self.settings.fingerprint(),
                "teams": await self._teams(),
                "started_at": self.now.isoformat(),
                "kind": self.kinds[0],
            }
        elif state.get("config") != self.settings.fingerprint():
            # Items already seen in this run may no longer be chosen: do not go on.
            raise ConnectorContentError(
                "Linear settings changed during the sync; the next sync starts again"
            )
        kind = KINDS[state["kind"]]
        nodes, after = await self.client.page(
            kind.listing,
            kind.root,
            {
                "filter": chosen_filter(kind, self.settings.team_ids),
                "first": min(self.page_size, ITEMS_PER_CALL),
                "after": state.get("after"),
                "includeArchived": self.settings.include_archived,
            },
        )
        documents = await load(self.client, self.scope, self.settings, kind, nodes)
        return documents, self._advance(state, after)

    async def _start_changes(self, state: Cursor) -> Cursor:
        teams = await self._teams()
        started = timestamp(state["started_at"])
        # A team that came or went concerns items that did not change themselves.
        if teams != state["teams"] or self.now - started > timedelta(days=TRASH_DAYS):
            raise FullPassNeededError
        return {
            "config": state["config"],
            "teams": teams,
            "since": (started - OVERLAP).isoformat(),
            "started_at": self.now.isoformat(),
            "kind": self.kinds[0],
        }

    async def changes(self, cursor: Mapping[str, Any]) -> Changes:
        state = dict(cursor)
        if state.get("config") != self.settings.fingerprint():
            raise FullPassNeededError
        if state["kind"] == DONE:
            state = await self._start_changes(state)
        kind = KINDS[state["kind"]]
        page = Changes()
        wanted: list[str] = []
        after = state.get("after")
        for _ in range(MAX_FOREIGN_CALLS):
            nodes, after = await self.client.page(
                kind.changes,
                kind.root,
                {
                    "filter": changed_filter(kind, state["since"]),
                    "first": min(self.page_size, CHANGES_PER_CALL),
                    "after": after,
                    "includeArchived": True,
                },
            )
            for node in nodes:
                chosen = in_scope(kind, node, self.settings)
                (wanted if chosen else page.gone).append(str(node["id"]))
            if wanted or after is None:
                break
        page.documents = await load_by_id(
            self.client, self.scope, self.settings, kind, dict.fromkeys(wanted)
        )
        present = {document.item.provider_item_id for document in page.documents}
        page.gone = [f"{kind.name}:{value}" for value in dict.fromkeys(page.gone + wanted)]
        page.gone = [item_id for item_id in page.gone if item_id not in present]
        page.cursor = self._advance(state, after)
        return page
