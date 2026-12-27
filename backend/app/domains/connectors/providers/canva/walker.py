"""One pass over the chosen folders and their subfolders.

Canva has no change feed, so a full pass and a delta walk the same lists; a delta reports only
designs whose signature differs from the pass before.

The cursor holds ids and short hashes only: ``todo`` (folders to open), ``at`` (the open folder
and its paging token), ``folders`` (queued or opened), ``seen`` (design id to signature), and in
a delta ``known``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.canva.client import (
    CanvaClient,
    CanvaForbiddenError,
    CanvaNotFoundError,
    CanvaRefusedError,
)
from app.domains.connectors.providers.canva.config import CanvaConfig, is_canva_id
from app.domains.connectors.providers.canva.normalizer import SyncScope, design_item, signature
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

# Both travel in the cursor, so they must stay small.
MAX_DESIGNS = 5000
MAX_SUBFOLDERS = 2000
# Calls in one step while nothing was found, so that many empty folders end no run.
CALLS_PER_STEP = 10


def new_state(phase: str, config: CanvaConfig) -> dict[str, Any]:
    return {
        "phase": phase,
        "cfg": config.fingerprint(),
        "todo": list(config.folders),
        "folders": list(config.folders),
        "at": None,
        "seen": {},
    }


def is_finished(state: dict[str, Any]) -> bool:
    return not state["todo"] and state["at"] is None


@dataclass
class Walk:
    client: CanvaClient
    config: CanvaConfig
    scope: SyncScope
    state: dict[str, Any]

    async def step(self, limit: int) -> list[NormalizedExternalItem]:
        """Advance ``state`` until there are items, the walk ends, or enough calls were made."""
        items: list[NormalizedExternalItem] = []
        for _ in range(CALLS_PER_STEP):
            if items or is_finished(self.state):
                break
            items = await self._page(min(max(limit, 1), 100))
        return items

    async def _page(self, limit: int) -> list[NormalizedExternalItem]:
        if self.state["at"] is None:
            self.state["at"] = [self.state["todo"].pop(0), "", False]
        folder, token, restarted = self.state["at"]
        params: dict[str, str | int] = {"item_types": "design,folder", "limit": limit}
        if token:
            params["continuation"] = token
        try:
            data = await self.client.get(f"/v1/folders/{folder}/items", params)
        except (CanvaForbiddenError, CanvaNotFoundError) as exc:
            if folder in self.config.folders:
                # Going on without it would remove everything in it, perhaps by mistake.
                raise ConnectorPermissionError(
                    "A chosen Canva folder is missing, or this account may not open it."
                ) from exc
            # Deleted or closed since its parent was listed: what is in it goes away.
            self.state["at"] = None
            return []
        except CanvaRefusedError:
            if not token or restarted:
                raise
            # The paging token ran out while the run waited: read this folder again.
            self.state["at"] = [folder, "", True]
            return []
        rows = data.get("items")
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ConnectorProviderUnavailableError("The answer of Canva has no list of items.")
        items: list[NormalizedExternalItem] = []
        for row in rows:
            if row.get("type") == "folder":
                self._add_folder(_entry(row, "folder"))
            elif row.get("type") == "design":
                item = self._design(_entry(row, "design"), folder)
                if item is not None:
                    items.append(item)
        following = data.get("continuation")
        if following is not None and not isinstance(following, str):
            raise ConnectorProviderUnavailableError("Canva sent an unreadable paging token.")
        if following and following == token:
            raise ConnectorProviderUnavailableError("Canva repeats the same page of a folder.")
        self.state["at"] = [folder, following, restarted] if following else None
        return items

    def _add_folder(self, entry: dict[str, Any]) -> None:
        folder = str(entry["id"])
        if folder in self.state["folders"]:
            return
        if len(self.state["folders"]) >= MAX_SUBFOLDERS:
            raise ConnectorContentError(
                f"More than {MAX_SUBFOLDERS} Canva folders are chosen. Choose fewer folders."
            )
        self.state["folders"].append(folder)
        self.state["todo"].append(folder)

    def _design(self, design: dict[str, Any], folder: str) -> NormalizedExternalItem | None:
        design_id = str(design["id"])
        seen: dict[str, str] = self.state["seen"]
        if design_id in seen:
            return None
        if len(seen) >= MAX_DESIGNS:
            raise ConnectorContentError(
                f"More than {MAX_DESIGNS} Canva designs are chosen. Choose fewer folders."
            )
        seen[design_id] = signature(design, folder)
        known: dict[str, str] | None = self.state.get("known")
        if known is not None and known.get(design_id) == seen[design_id]:
            return None
        return design_item(self.scope, design, folder)


def _entry(row: dict[str, Any], kind: str) -> dict[str, Any]:
    entry = row.get(kind)
    if not isinstance(entry, dict) or not is_canva_id(entry.get("id")):
        raise ConnectorProviderUnavailableError(f"The answer of Canva has a {kind} without id.")
    return entry
