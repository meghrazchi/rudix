"""One pass over the chosen boards, one board per page.

Miro has no change log, so a full pass and a delta read the same boards; the engine skips what
did not change. A delta knows what the pass before it saw and can name what is gone. The cursor
holds ids only: ``at`` (next board), ``opened``, ``seen``, and in a delta ``known``.
"""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.miro.access import board_access
from app.domains.connectors.providers.miro.boards import (
    is_readable_file,
    open_board,
    read_items,
)
from app.domains.connectors.providers.miro.client import (
    MiroClient,
    MiroNotFoundError,
)
from app.domains.connectors.providers.miro.config import MiroConfig
from app.domains.connectors.providers.miro.normalizer import (
    SyncScope,
    board_item,
    file_item,
    sections,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

# What was seen travels in the cursor, so it must stay small.
MAX_SEEN = 6000
# Boards that are gone cost one call each; after this many the page ends empty.
_SKIPS_PER_PAGE = 5


def new_state(phase: str, config: MiroConfig) -> dict[str, Any]:
    return {"phase": phase, "cfg": config.fingerprint(), "at": 0, "opened": 0, "seen": []}


def is_finished(state: dict[str, Any], config: MiroConfig) -> bool:
    return int(state["at"]) >= len(config.boards)


async def step(
    client: MiroClient, config: MiroConfig, scope: SyncScope, state: dict[str, Any]
) -> list[NormalizedExternalItem]:
    """Advance ``state`` past the next board that can be opened."""
    items: list[NormalizedExternalItem] = []
    for _ in range(_SKIPS_PER_PAGE):
        if is_finished(state, config):
            break
        items = await _board(client, config, scope, config.boards[state["at"]])
        state["at"] += 1
        if items:
            state["opened"] += 1
            break
    if is_finished(state, config) and not state["opened"]:
        # Losing everything at once is more likely a lost permission than a clean-up.
        raise ConnectorPermissionError(
            "None of the chosen Miro boards can be opened. Check the account and the boards."
        )
    state["seen"] += [item.provider_item_id for item in items]
    if len(state["seen"]) > MAX_SEEN:
        raise ConnectorContentError(
            f"The chosen Miro boards hold more than {MAX_SEEN} files. Choose fewer boards."
        )
    return items


async def _board(
    client: MiroClient, config: MiroConfig, scope: SyncScope, board_id: str
) -> list[NormalizedExternalItem]:
    board = await open_board(client, config, board_id)
    if board is None:
        return []
    try:
        found, cut = await read_items(client, board_id)
    except (MiroNotFoundError, ConnectorPermissionError):
        return []  # gone or closed since it was opened
    access = board_access(board, config.team_id)
    items = [board_item(scope, board, sections(found), access, cut=cut)]
    if config.include_documents:
        files = sorted((item for item in found if is_readable_file(item)), key=lambda i: i["id"])
        items += [file_item(scope, board, item, access) for item in files]
    return items
