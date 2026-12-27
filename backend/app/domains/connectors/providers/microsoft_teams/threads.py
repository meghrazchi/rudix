"""Reading threads of one channel: list pages, single threads, membership type."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core.logging import get_logger
from app.domains.connectors.providers.microsoft_teams.client import (
    MAX_MESSAGES_PER_PAGE,
    GraphNotFoundError,
    GraphSession,
    channel_url,
    next_link,
    rows,
)
from app.domains.connectors.providers.microsoft_teams.config import ChannelRef
from app.domains.connectors.providers.microsoft_teams.normalizer import (
    Thread,
    message_id,
    render_thread,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

logger = get_logger("connectors.microsoft_teams")


@dataclass(frozen=True)
class ThreadPage:
    """Threads active since the cutoff; ``next`` is None when nothing newer can follow."""

    threads: tuple[Thread, ...]
    next: str | None


def is_standard(channel: dict[str, Any]) -> bool:
    """Only standard channels are read. A channel without a type is an error, not a guess."""
    membership_type = channel.get("membershipType")
    if not isinstance(membership_type, str):
        raise ConnectorContentError("Microsoft Graph sent a channel without a membership type")
    return membership_type == "standard"


async def chosen_channel_name(graph: GraphSession, channel: ChannelRef) -> str | None:
    """The channel's name, or None when it is not a standard channel and must be skipped."""
    try:
        details = await graph.channel(channel)
    except ConnectorPermissionError as exc:
        # Shown to the admin. Going on would hide that a chosen channel is no longer synced.
        raise ConnectorPermissionError(
            "A chosen Teams channel was deleted or is closed to the signed-in account. "
            "Choose the channels again."
        ) from exc
    if not is_standard(details):
        logger.info("connector.teams.channel_skipped", reason="not_a_standard_channel")
        return None
    return str(details.get("displayName") or "")


async def _replies(
    graph: GraphSession, channel: ChannelRef, root: dict[str, Any]
) -> tuple[dict[str, Any], ...]:
    thread_id = message_id(root)
    if "replies" not in root:
        return tuple(await graph.replies(channel, thread_id))
    replies = rows(root, "replies")
    within = (channel.team_id, channel.channel_id, thread_id)
    more = next_link(
        {"@odata.nextLink": root.get("replies@odata.nextLink")}, current="", within=within
    )
    if more is not None:
        replies = [*replies, *await graph.all_rows(more, within=within)]
    return tuple({message_id(reply): reply for reply in replies}.values())


async def list_threads(
    graph: GraphSession,
    channel: ChannelRef,
    *,
    url: str | None,
    cutoff: datetime,
    page_size: int,
) -> ThreadPage:
    """One page of the channel's posts with replies, most recently active thread first.

    Microsoft documents that order, so a page with only older threads ends the list. A page
    that is not in that order proves nothing, and reading goes on.
    """
    top = max(1, min(page_size, MAX_MESSAGES_PER_PAGE))
    current = url or f"{channel_url(channel)}/messages?$top={top}&$expand=replies"
    data = await graph.get(current)
    threads: dict[str, Thread] = {}
    for root in rows(data):
        thread = Thread(channel, root, await _replies(graph, channel, root))
        threads[thread.id] = thread
    following = next_link(data, current=current, within=(channel.team_id, channel.channel_id))
    times = [thread.last_modified for thread in threads.values()]
    if times and times[0] < cutoff and times == sorted(times, reverse=True):
        following = None
    active = tuple(thread for thread in threads.values() if thread.last_modified >= cutoff)
    return ThreadPage(active, following)


async def read_thread(graph: GraphSession, channel: ChannelRef, thread_id: str) -> Thread | None:
    """The thread as it is now, or None when Graph no longer has the post."""
    try:
        root = await graph.message(channel, thread_id)
        return Thread(channel, root, tuple(await graph.replies(channel, thread_id)))
    except GraphNotFoundError:
        return None


async def thread_document(
    graph: GraphSession, channel: ChannelRef, thread_id: str
) -> tuple[str, str] | None:
    thread = await read_thread(graph, channel, thread_id)
    return render_thread(thread) if thread is not None else None
