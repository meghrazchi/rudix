"""The full pass: every chosen channel, page by page.

The first page is empty and only starts the pass, so the last cursor is never empty and
always holds ``started_at``: the first delta run reads every change since that moment.

Per channel: stage ``all`` reads the history window, then stage ``recent`` reads the top of
the list again. A thread that got a reply while older pages were read moved to the top and
would otherwise be missed, and a missed thread is removed at the end of the pass.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.core.logging import get_logger
from app.domains.connectors.providers.microsoft_teams.client import GraphSession
from app.domains.connectors.providers.microsoft_teams.config import (
    ChannelRef,
    history_cutoff,
    parse_channel,
)
from app.domains.connectors.providers.microsoft_teams.normalizer import Thread, parse_time
from app.domains.connectors.providers.microsoft_teams.threads import is_standard, list_threads
from app.domains.connectors.services.provider_adapter import ConnectorContentError

PHASE_FULL = "full"
# Clock differences between Rudix and Microsoft, and changes that show up late.
OVERLAP = timedelta(minutes=10)

logger = get_logger("connectors.microsoft_teams")


@dataclass(frozen=True)
class FullStep:
    threads: tuple[Thread, ...]
    channel_name: str
    next_cursor: dict[str, Any] | None


def start_cursor(channels: list[ChannelRef], now: datetime) -> dict[str, Any]:
    return {
        "phase": PHASE_FULL,
        "started_at": now.isoformat(),
        "channels": [channel.key for channel in channels],
        "index": 0,
        "stage": "all",
        "name": "",
        "next": None,
    }


def _advance(cursor: dict[str, Any], *, skip_channel: bool = False) -> dict[str, Any] | None:
    if cursor["stage"] == "all" and not skip_channel:
        return {**cursor, "stage": "recent", "next": None}
    index = cursor["index"] + 1
    if index >= len(cursor["channels"]):
        return None
    return {**cursor, "index": index, "stage": "all", "name": "", "next": None}


async def full_step(
    graph: GraphSession,
    cursor: dict[str, Any],
    *,
    channels: list[ChannelRef],
    credential: dict[str, Any],
    page_size: int,
    now: Callable[[], datetime],
) -> FullStep:
    if cursor.get("phase") != PHASE_FULL:
        return FullStep((), "", start_cursor(channels, now()))
    if cursor["channels"] != [channel.key for channel in channels]:
        # Going on would leave threads of a deselected channel marked as seen.
        raise ConnectorContentError("The chosen Teams channels changed during the sync")
    channel = channels[cursor["index"]]
    started_at = parse_time(cursor["started_at"])
    if cursor["stage"] == "all" and cursor["next"] is None:
        details = await graph.channel(channel)
        if not is_standard(details):
            log_skipped_channel()
            return FullStep((), "", _advance(cursor, skip_channel=True))
        cursor = {**cursor, "name": str(details.get("displayName") or "")}
    recent = cursor["stage"] == "recent"
    page = await list_threads(
        graph,
        channel,
        url=cursor["next"],
        cutoff=started_at - OVERLAP if recent else history_cutoff(credential, started_at),
        page_size=page_size,
    )
    following = {**cursor, "next": page.next} if page.next else _advance(cursor)
    return FullStep(page.threads, cursor["name"], following)


def log_skipped_channel() -> None:
    logger.info("connector.teams.channel_skipped", reason="not_a_standard_channel")


def stored_channel(key: str) -> ChannelRef:
    channel = parse_channel(key)
    if channel is None:
        raise ConnectorContentError("The stored Teams sync position is not valid")
    return channel
