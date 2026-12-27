"""One page of the listing: the chosen content types one after another, then the assets.

It uses the cursor pagination of the Delivery API, so an entry that is published or removed
meanwhile does not push others past the reader.
"""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.contentful.client import (
    ContentfulClient,
    ContentfulRefusedError,
    ContentfulTooLargeError,
    query_value,
)
from app.domains.connectors.providers.contentful.config import Settings
from app.domains.connectors.providers.contentful.links import read_linked, read_query
from app.domains.connectors.providers.contentful.normalizer import (
    Scope,
    asset_file,
    asset_item,
    entry_item,
)
from app.domains.connectors.providers.contentful.render import Source
from app.domains.connectors.providers.contentful.schema import Schema, dicts, ident
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

ASSETS = "@assets"
# Entries read at once. With their linked entries one call stays at about a hundred requests.
MAX_PAGE = 25
# Listings asked for in one call while they give nothing.
_MAX_LISTINGS = 5

State = dict[str, Any]


class Walker:
    def __init__(
        self, client: ContentfulClient, settings: Settings, schema: Schema, scope: Scope
    ) -> None:
        self.client = client
        self.settings = settings
        self.schema = schema
        self.scope = scope

    async def page(self, state: State, size: int) -> tuple[list[NormalizedExternalItem], State]:
        """The items and the state behind them; ``state["done"]`` when nothing is left."""
        if not any(kind in self.schema.types for kind in self.settings.content_types):
            raise ConnectorPermissionError(
                "None of the chosen Contentful content types exists any more. Choose again."
            )
        steps = [*self.settings.content_types]
        if self.settings.include_assets:
            steps.append(ASSETS)
        state = dict(state)
        items: list[NormalizedExternalItem] = []
        asked = 0
        step = int(state.get("step") or 0)
        while not items and step < len(steps) and asked < _MAX_LISTINGS:
            if steps[step] == ASSETS or steps[step] in self.schema.types:
                items = await self._listing(steps[step], state, size)
                asked += 1
            else:
                state.pop("next", None)
            if not state.get("next"):
                step += 1
                state.pop("restarted", None)
                state.pop("limit", None)
            state["step"] = step
        state["done"] = step >= len(steps)
        return items, state

    async def _listing(self, kind: str, state: State, size: int) -> list[NormalizedExternalItem]:
        """One page of one listing; sets ``state["next"]``."""
        path = "assets" if kind == ASSETS else "entries"
        limit = min(int(state.get("limit") or MAX_PAGE), max(1, size))
        token = state.get("next")
        while True:
            # The position holds every other parameter of the first request.
            query = {"limit": str(limit)}
            if token:
                query["pageNext"] = str(token)
            else:
                query.update(cursor="true", order="sys.createdAt")
                query.update(read_query(self.settings.locale, asset=kind == ASSETS))
                if kind != ASSETS:
                    query["content_type"] = kind
            try:
                answer = await self.client.get(path, query)
                break
            except ContentfulTooLargeError:
                if limit == 1:
                    raise
                limit //= 2
                state["limit"] = limit
            except ContentfulRefusedError:
                # A position can lose its worth; the listing then starts again, once.
                if not token or state.get("restarted"):
                    raise
                token = None
                state["restarted"] = True
        pages = answer.get("pages")
        if not isinstance(pages, dict):
            raise ConnectorProviderUnavailableError("Contentful did not say where the list ends.")
        following = query_value(pages.get("next"), "pageNext")
        if pages.get("next") and not following:
            raise ConnectorProviderUnavailableError("Contentful named no readable next page.")
        state["next"] = following
        rows = [row for row in dicts(answer.get("items"), path) if ident(row)]
        if kind == ASSETS:
            return self._assets(rows, state)
        return await self._entries(rows)

    def _assets(self, rows: list[dict[str, Any]], state: State) -> list[NormalizedExternalItem]:
        account, settings = self.client.account, self.settings
        items = []
        for row in rows:
            if file := asset_file(row, account, settings):
                items.append(asset_item(row, file, self.scope, account, settings))
            elif "since" in state and str(row["sys"].get("updatedAt")) > str(state["since"] or ""):
                # Its file may have been one Rudix took before; a full pass then removes that.
                state["full"] = True
        return items

    async def _entries(self, rows: list[dict[str, Any]]) -> list[NormalizedExternalItem]:
        source = Source(self.schema, self.settings.locale)
        linked = await read_linked(self.client, rows, source, self.settings)
        account, settings = self.client.account, self.settings
        return [
            entry_item(row, source, links, self.scope, account, settings)
            for row, links in zip(rows, linked, strict=True)
        ]
