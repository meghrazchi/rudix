"""The delta run: what changed in every chosen channel since the last run.

Between runs the cursor is ``{"phase": "idle", "channels": {key: {"since", "link"}}}``.
Stages of one channel, one page or a few threads per step:

- ``changes``: the message delta query names the threads that changed. A reply names its post.
- ``recent``: the list of posts, most recently active thread first, down to ``since``. It
  brings most of those threads in one call, and it finds a new, edited, or deleted reply even
  when the delta query does not report replies.
- ``pending``: named threads the list did not bring are read one by one.

When Graph lost the delta position, ``recent`` still brings what changed since the last run, and
the run ends by asking for a full pass, which also finds what disappeared. A full pass is asked
for at once when the cursor does not fit: other channels, or a longer break than the delta query
reaches back.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from app.domains.connectors.providers.microsoft_teams.client import (
    MAX_MESSAGES_PER_PAGE,
    DeltaTokenLostError,
    GraphBadRequestError,
    GraphSession,
    channel_url,
    checked_link,
    next_link,
    rows,
)
from app.domains.connectors.providers.microsoft_teams.config import ChannelRef
from app.domains.connectors.providers.microsoft_teams.full_pass import OVERLAP, PHASE_FULL
from app.domains.connectors.providers.microsoft_teams.normalizer import (
    Thread,
    parse_time,
    root_id,
)
from app.domains.connectors.providers.microsoft_teams.threads import (
    chosen_channel_name,
    list_threads,
    logger,
    read_thread,
)
from app.domains.connectors.services.provider_adapter import ConnectorContentError

_IDLE = "idle"
_RUNNING = "delta"
# The delta query returns about eight months; stay well inside.
DELTA_REACH = timedelta(days=210)
_THREADS_PER_STEP = 5

_FRESH_CHANNEL: dict[str, Any] = {
    "stage": "start",
    "next": None,
    "name": "",
    "pending": [],
    "link": None,
    "channel_started": None,
}


@dataclass
class DeltaStep:
    next_cursor: dict[str, Any] | None = None
    threads: tuple[Thread, ...] = ()
    deleted_ids: list[str] = field(default_factory=list)
    channel_name: str = ""
    full_pass_needed: bool = False

    @property
    def has_more(self) -> bool:
        return self.next_cursor is not None and self.next_cursor["phase"] == _RUNNING


def _begin(
    cursor: dict[str, Any], channels: list[ChannelRef], now: datetime
) -> dict[str, Any] | None:
    """The run's first cursor, or None when changes since ``cursor`` cannot tell everything."""
    if cursor.get("phase") == PHASE_FULL:
        states = {key: {"since": cursor["started_at"], "link": None} for key in cursor["channels"]}
    elif cursor.get("phase") == _IDLE:
        states = cursor["channels"]
    else:
        return None
    if set(states) != {channel.key for channel in channels}:
        return None
    if any(now - parse_time(state["since"]) >= DELTA_REACH for state in states.values()):
        return None
    return {"phase": _RUNNING, "states": states, "index": 0, "lost": False, **_FRESH_CHANNEL}


async def delta_step(
    graph: GraphSession,
    cursor: dict[str, Any],
    *,
    channels: list[ChannelRef],
    page_size: int,
    now: Callable[[], datetime],
) -> DeltaStep:
    if cursor.get("phase") != _RUNNING:
        begun = _begin(cursor, channels, now())
        if begun is None:
            return DeltaStep(full_pass_needed=True)
        cursor = begun
    elif set(cursor["states"]) != {channel.key for channel in channels}:
        return DeltaStep(full_pass_needed=True)  # The choice changed while the run waited.
    channel = channels[cursor["index"]]
    if cursor["stage"] == "start":
        started_at = now().isoformat()
        name = await chosen_channel_name(graph, channel)
        cursor = {**cursor, "stage": "changes", "name": name or "", "channel_started": started_at}
        if name is None:
            return _finish(cursor, channels)
    if cursor["stage"] == "changes":
        return await _changes(graph, cursor, channel)
    if cursor["stage"] == "recent":
        return await _recent(graph, cursor, channels, page_size=page_size)
    return await _pending(graph, cursor, channels)


def _finish(cursor: dict[str, Any], channels: list[ChannelRef], **found: Any) -> DeltaStep:
    """Store the channel's new position and go to the next channel, or end the run."""
    key = channels[cursor["index"]].key
    state = {"since": cursor["channel_started"], "link": cursor["link"]}
    states = {**cursor["states"], key: state}
    index = cursor["index"] + 1
    if index < len(channels):
        following = {**cursor, "states": states, "index": index, **_FRESH_CHANNEL}
        return DeltaStep(following, **found)
    idle = {"phase": _IDLE, "channels": states}
    return DeltaStep(idle, full_pass_needed=cursor["lost"], **found)


def _first_delta_url(channel: ChannelRef, since: datetime) -> str:
    moment = (since - OVERLAP).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    condition = quote(f"lastModifiedDateTime gt {moment}", safe="")
    return f"{channel_url(channel)}/messages/delta?$top={MAX_MESSAGES_PER_PAGE}&$filter={condition}"


async def _changes(graph: GraphSession, cursor: dict[str, Any], channel: ChannelRef) -> DeltaStep:
    state = cursor["states"][channel.key]
    within = (channel.team_id, channel.channel_id)
    stored = cursor["next"] or state["link"]
    url = stored or _first_delta_url(channel, parse_time(state["since"]))
    try:
        data = await graph.get(url)
    except (DeltaTokenLostError, GraphBadRequestError):
        logger.warning("connector.teams.delta_position_lost", had_position=stored is not None)
        # Without a position nothing is lost: the list below covers the same time.
        lost = cursor["lost"] or stored is not None
        return DeltaStep({**cursor, "stage": "recent", "next": None, "lost": lost})
    pending = list(dict.fromkeys([*cursor["pending"], *(root_id(row) for row in rows(data))]))
    cursor = {**cursor, "pending": pending}
    following = next_link(data, current=url, within=within)
    if following is not None:
        return DeltaStep({**cursor, "next": following})
    if data.get("@odata.deltaLink") is None:
        raise ConnectorContentError("Microsoft Graph ended a delta round without a delta link")
    link = checked_link(data["@odata.deltaLink"], within=within)
    return DeltaStep({**cursor, "stage": "recent", "next": None, "link": link})


async def _recent(
    graph: GraphSession, cursor: dict[str, Any], channels: list[ChannelRef], *, page_size: int
) -> DeltaStep:
    channel = channels[cursor["index"]]
    since = parse_time(cursor["states"][channel.key]["since"])
    page = await list_threads(
        graph, channel, url=cursor["next"], cutoff=since - OVERLAP, page_size=page_size
    )
    read = {thread.id for thread in page.threads}
    cursor = {**cursor, "pending": [key for key in cursor["pending"] if key not in read]}
    found: dict[str, Any] = {"threads": page.threads, "channel_name": cursor["name"]}
    if page.next:
        return DeltaStep({**cursor, "next": page.next}, **found)
    if cursor["pending"]:
        return DeltaStep({**cursor, "stage": "pending", "next": None}, **found)
    return _finish(cursor, channels, **found)


async def _pending(
    graph: GraphSession, cursor: dict[str, Any], channels: list[ChannelRef]
) -> DeltaStep:
    channel = channels[cursor["index"]]
    batch, rest = cursor["pending"][:_THREADS_PER_STEP], cursor["pending"][_THREADS_PER_STEP:]
    threads, deleted = [], []
    for thread_id in batch:
        thread = await read_thread(graph, channel, thread_id)
        if thread is None:
            deleted.append(channel.item_id(thread_id))
        else:
            threads.append(thread)
    found: dict[str, Any] = {
        "threads": tuple(threads),
        "deleted_ids": deleted,
        "channel_name": cursor["name"],
    }
    if rest:
        return DeltaStep({**cursor, "pending": rest}, **found)
    return _finish(cursor, channels, **found)
