"""The delta run: what changed in every chosen channel since the last run.

Between runs the cursor is ``{"phase": "idle", "channels": {key: {"since", "link"}}}``.
Stages of one channel, one page or a few threads per step:

- ``changes``: the message delta query names the threads that changed. A reply names its post.
- ``recent``: the list of posts, most recently active thread first, down to ``since``. It
  brings most of those threads in one call, and it finds a new, edited, or deleted reply even
  when the delta query does not report replies.
- ``pending``: named threads the list did not bring are read one by one.
- ``reread``: replaces the three above when there is no usable position: a new channel, a lost
  delta token, or more time since the last run than the delta query reaches back. It reads the
  whole history window. Deleted posts stay in the list with a deletion time, so they are seen.
- ``drop``: a channel that is no longer chosen; its threads are removed.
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
from app.domains.connectors.providers.microsoft_teams.config import ChannelRef, history_cutoff
from app.domains.connectors.providers.microsoft_teams.full_pass import (
    OVERLAP,
    PHASE_FULL,
    log_skipped_channel,
    logger,
    stored_channel,
)
from app.domains.connectors.providers.microsoft_teams.normalizer import (
    Thread,
    parse_time,
    root_id,
)
from app.domains.connectors.providers.microsoft_teams.threads import (
    is_standard,
    list_threads,
    read_thread,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

_IDLE = "idle"
_RUNNING = "delta"
# The delta query returns about eight months; stay well inside.
_DELTA_REACH = timedelta(days=210)
_THREADS_PER_STEP = 5


@dataclass
class DeltaStep:
    next_cursor: dict[str, Any]
    threads: tuple[Thread, ...] = ()
    deleted_ids: list[str] = field(default_factory=list)
    channel_name: str = ""

    @property
    def has_more(self) -> bool:
        return bool(self.next_cursor["phase"] == _RUNNING)


def _begin(cursor: dict[str, Any], channels: list[ChannelRef]) -> dict[str, Any]:
    if cursor.get("phase") == PHASE_FULL:
        states = {key: {"since": cursor["started_at"], "link": None} for key in cursor["channels"]}
    elif cursor.get("phase") == _IDLE:
        states = dict(cursor["channels"])
    else:
        states = {}  # Not a position of this connector: read everything again.
    chosen = [channel.key for channel in channels]
    dropped = [key for key in states if key not in chosen]
    return {
        "phase": _RUNNING,
        "states": states,
        "queue": [*dropped, *chosen],
        "dropped": dropped,
        "index": 0,
        **_FRESH_CHANNEL,
    }


_FRESH_CHANNEL: dict[str, Any] = {
    "stage": "start",
    "next": None,
    "name": "",
    "pending": [],
    "link": None,
    "channel_started": None,
}


def _finish(cursor: dict[str, Any], state: dict[str, Any] | None) -> dict[str, Any]:
    """Store the channel's new position and go to the next channel, or end the run."""
    key = cursor["queue"][cursor["index"]]
    states = {name: value for name, value in cursor["states"].items() if name != key}
    if state is not None:
        states[key] = state
    index = cursor["index"] + 1
    if index >= len(cursor["queue"]):
        return {"phase": _IDLE, "channels": states}
    return {**cursor, "states": states, "index": index, **_FRESH_CHANNEL}


def _done(cursor: dict[str, Any]) -> dict[str, Any]:
    return _finish(cursor, {"since": cursor["channel_started"], "link": cursor["link"]})


async def delta_step(
    graph: GraphSession,
    cursor: dict[str, Any],
    *,
    channels: list[ChannelRef],
    credential: dict[str, Any],
    page_size: int,
    now: Callable[[], datetime],
) -> DeltaStep:
    if cursor.get("phase") != _RUNNING:
        cursor = _begin(cursor, channels)
    channel = stored_channel(cursor["queue"][cursor["index"]])
    if channel.key in cursor["dropped"]:
        return await _drop(graph, cursor, channel, page_size=page_size)
    if cursor["stage"] == "start":
        started = await _start(graph, cursor, channel, now())
        if started is None:
            log_skipped_channel()
            return DeltaStep(_finish(cursor, {"since": now().isoformat(), "link": None}))
        cursor = started
    if cursor["stage"] == "changes":
        return await _changes(graph, cursor, channel)
    if cursor["stage"] == "pending":
        return await _pending(graph, cursor, channel)
    if cursor["stage"] == "recent":
        cutoff = parse_time(cursor["states"][channel.key]["since"]) - OVERLAP
    else:
        cutoff = history_cutoff(credential, parse_time(cursor["channel_started"]))
    return await _list(graph, cursor, channel, cutoff=cutoff, page_size=page_size)


async def _start(
    graph: GraphSession, cursor: dict[str, Any], channel: ChannelRef, now: datetime
) -> dict[str, Any] | None:
    details = await graph.channel(channel)
    if not is_standard(details):
        return None
    state = cursor["states"].get(channel.key)
    usable = state is not None and now - parse_time(state["since"]) < _DELTA_REACH
    return {
        **cursor,
        "stage": "changes" if usable else "reread",
        "name": str(details.get("displayName") or ""),
        "channel_started": now.isoformat(),
    }


def _first_delta_url(channel: ChannelRef, since: datetime) -> str:
    moment = (since - OVERLAP).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    condition = quote(f"lastModifiedDateTime gt {moment}", safe="")
    return f"{channel_url(channel)}/messages/delta?$top={MAX_MESSAGES_PER_PAGE}&$filter={condition}"


async def _changes(graph: GraphSession, cursor: dict[str, Any], channel: ChannelRef) -> DeltaStep:
    state = cursor["states"][channel.key]
    within = (channel.team_id, channel.channel_id)
    url = cursor["next"] or state["link"]
    url = url or _first_delta_url(channel, parse_time(state["since"]))
    try:
        data = await graph.get(url)
    except (DeltaTokenLostError, GraphBadRequestError):
        logger.warning("connector.teams.delta_position_lost")
        return DeltaStep({**cursor, "stage": "reread", "next": None, "pending": []})
    pending = list(dict.fromkeys([*cursor["pending"], *(root_id(row) for row in rows(data))]))
    cursor = {**cursor, "pending": pending}
    following = next_link(data, current=url, within=within)
    if following is not None:
        return DeltaStep({**cursor, "next": following})
    if data.get("@odata.deltaLink") is None:
        raise ConnectorContentError("Microsoft Graph ended a delta round without a delta link")
    link = checked_link(data["@odata.deltaLink"], within=within)
    return DeltaStep({**cursor, "stage": "recent", "next": None, "link": link})


async def _list(
    graph: GraphSession,
    cursor: dict[str, Any],
    channel: ChannelRef,
    *,
    cutoff: datetime,
    page_size: int,
) -> DeltaStep:
    page = await list_threads(
        graph, channel, url=cursor["next"], cutoff=cutoff, page_size=page_size
    )
    read = {thread.id for thread in page.threads}
    cursor = {**cursor, "pending": [key for key in cursor["pending"] if key not in read]}
    if page.next:
        following = {**cursor, "next": page.next}
    elif cursor["pending"]:
        following = {**cursor, "stage": "pending", "next": None}
    else:
        following = _done(cursor)
    return DeltaStep(following, threads=page.threads, channel_name=cursor["name"])


async def _pending(graph: GraphSession, cursor: dict[str, Any], channel: ChannelRef) -> DeltaStep:
    batch, rest = cursor["pending"][:_THREADS_PER_STEP], cursor["pending"][_THREADS_PER_STEP:]
    threads, deleted = [], []
    for thread_id in batch:
        thread = await read_thread(graph, channel, thread_id)
        if thread is None:
            deleted.append(channel.item_id(thread_id))
        else:
            threads.append(thread)
    following = {**cursor, "pending": rest} if rest else _done(cursor)
    return DeltaStep(
        following, threads=tuple(threads), deleted_ids=deleted, channel_name=cursor["name"]
    )


async def _drop(
    graph: GraphSession, cursor: dict[str, Any], channel: ChannelRef, *, page_size: int
) -> DeltaStep:
    try:
        page = await list_threads(
            graph, channel, url=cursor["next"], cutoff=None, page_size=page_size
        )
    except ConnectorPermissionError:
        # Its threads can no longer be listed; only the next full pass can remove them.
        logger.warning("connector.teams.deselected_channel_unreadable")
        return DeltaStep(_finish(cursor, None))
    deleted = [thread.item_id for thread in page.threads]
    following = {**cursor, "next": page.next} if page.next else _finish(cursor, None)
    return DeltaStep(following, deleted_ids=deleted)
