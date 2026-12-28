"""Walks the chosen channels, newest message first, in small steps that can stop anywhere.

One step is one Slack call. The state is a JSON cursor with ids and times but no message text:
texts of a partly read thread or day wait in memory, and when they are gone (restart, other
worker) that thread or day is read again. So a run makes progress even at one call per minute.

``seen`` lists the items found in the days that the next change run reads again. What was seen
before and is missing now was deleted, or moved from a day to a thread or back.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import date, datetime, timedelta
from typing import Any
from uuid import uuid4

from app.core.logging import get_logger
from app.domains.connectors.providers.slack.access import is_direct_message, is_private
from app.domains.connectors.providers.slack.client import (
    SlackClient,
    SlackContentError,
    SlackPermissionError,
    bad_answer,
    next_cursor,
    rows,
)
from app.domains.connectors.providers.slack.config import SlackConfig
from app.domains.connectors.providers.slack.directory import Directory
from app.domains.connectors.providers.slack.normalizer import (
    Channel,
    Document,
    Message,
    Origin,
    day_document,
    day_id,
    document_item,
    file_item,
    is_human,
    readable_file,
    thread_document,
)
from app.domains.connectors.providers.slack.timeline import (
    day_start,
    days_from,
    is_ts,
    just_before,
    next_day,
    ts_day,
    ts_of,
    ts_time,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

STATE_VERSION = 1
# A reply does not move its parent and an edit leaves no trace, so a change run reads the
# last days again. Full passes find changes to older messages.
REREAD_DAYS = 7
# Slack calls per page of the engine; each page is stored before the next one starts.
MAX_STEPS = 10
_HISTORY = "conversations.history"
_REPLIES = "conversations.replies"
_logger = get_logger("connectors.slack")

Buffer = tuple[Message, ...]


def window_start(started_at: str) -> str:
    return day_start((ts_time(started_at) - timedelta(days=REREAD_DAYS)).date())


def new_state(
    mode: str,
    *,
    now: datetime,
    channels: list[str],
    history: str,
    previous: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The first cursor of a run; ``previous`` is the last cursor of the run before."""
    before = previous or {}
    since, known = before.get("started_at"), before.get("seen")
    return {
        "v": STATE_VERSION,
        "mode": mode,
        "started_at": ts_of(now),
        "history": history,
        "window": max(history, window_start(since)) if since else history,
        "todo": channels,
        "known": known or {},
        "seen": {},
        "lost": False,
        "ch": None,
    }


def can_continue(cursor: dict[str, Any]) -> bool:
    """True for the last cursor of an earlier run."""
    known = cursor.get("seen")
    return (
        cursor.get("v") == STATE_VERSION
        and is_ts(cursor.get("started_at"))
        and (isinstance(known, dict))
    )


def is_state(cursor: dict[str, Any], mode: str) -> bool:
    return cursor.get("v") == STATE_VERSION and cursor.get("mode") == mode


async def open_channel(
    client: SlackClient, channel_id: str, *, include_private: bool
) -> Channel | None:
    """The channel, or None when Slack says that the app may not read it, or Rudix may not.

    That is an answer, not a failure: the run goes on, so the documents of this channel are
    removed and the readers of all other channels stay up to date.
    """
    try:
        data = await client.call("conversations.info", channel=channel_id)
    except SlackPermissionError as exc:
        # Slack answers like this for a channel that was deleted or turned private.
        if exc.code in ("channel_not_found", "missing_scope"):
            return None
        raise
    raw = data.get("channel")
    if not isinstance(raw, dict) or raw.get("id") != channel_id:
        raise bad_answer("conversations.info", "no channel")
    private = is_private(raw)
    if is_direct_message(raw) or (private and not include_private):
        return None
    if raw.get("is_member") is False:  # Never invited, or removed again.
        return None
    return Channel(id=channel_id, name=str(raw.get("name") or channel_id), private=private)


async def replies_page(
    client: SlackClient, channel_id: str, ts: str, cursor: str | None, read: Buffer, limit: int
) -> tuple[Buffer, str | None]:
    """The next replies of a thread added to ``read``, and the cursor of the page after."""
    data = await client.messages(_REPLIES, limit, channel=channel_id, ts=ts, cursor=cursor)
    after = next_cursor(data)
    if after is None and data.get("has_more"):
        raise bad_answer(_REPLIES, "more replies without a cursor")
    known = {message["ts"] for message in read}
    # Slack can repeat the parent on every page.
    fresh = [m for m in _checked(_REPLIES, data) if m["ts"] not in known]
    if after is not None and (after == cursor or not fresh):
        raise bad_answer(_REPLIES, "paging does not move on")
    return (*read, *fresh), after


async def history_page(
    client: SlackClient, channel_id: str, oldest: str, latest: str, limit: int
) -> tuple[list[Message], bool]:
    """Messages from ``oldest`` up to but without ``latest``, newest first, and "more"."""
    data = await client.messages(
        _HISTORY, limit, channel=channel_id, oldest=just_before(oldest), latest=latest
    )
    more = data.get("has_more")
    if not isinstance(more, bool):
        raise bad_answer(_HISTORY, "no has_more")
    messages = sorted(_checked(_HISTORY, data), key=lambda m: str(m["ts"]), reverse=True)
    if messages and not (oldest <= messages[-1]["ts"] and messages[0]["ts"] < latest):
        raise bad_answer(_HISTORY, "messages outside the requested time")
    if more and not messages:
        raise bad_answer(_HISTORY, "an empty page before the end")
    return messages, more


def _checked(method: str, data: dict[str, Any]) -> list[Message]:
    messages = rows(method, data, "messages")
    if not all(isinstance(m, dict) and is_ts(m.get("ts")) for m in messages):
        raise bad_answer(method, "a message without a time")
    return messages


def has_thread(message: Message) -> bool:
    return bool(message.get("reply_count")) and message.get("thread_ts") == message["ts"]


def is_reply(message: Message) -> bool:
    return message.get("thread_ts") not in (None, message["ts"])


class Walk:
    def __init__(
        self,
        state: dict[str, Any],
        *,
        client: SlackClient,
        config: SlackConfig,
        origin: Origin,
        directory: Directory,
        credential: dict[str, Any],
        buffers: ScopedMemory[Buffer],
        page_size: int,
        max_file_bytes: int,
    ) -> None:
        self.state = state
        self.items: dict[str, NormalizedExternalItem] = {}
        self.texts: dict[str, str] = {}
        self.deleted: list[str] = []
        self._client = client
        self._config = config
        self._origin = origin
        self._directory = directory
        self._credential = credential
        self._buffers = buffers
        self._page_size = page_size
        self._max_file_bytes = max_file_bytes

    @property
    def finished(self) -> bool:
        return self.state["ch"] is None and not self.state["todo"]

    async def run(self) -> None:
        """Up to ``MAX_STEPS`` steps. When Slack stops answering, keep what was read."""
        for step in range(MAX_STEPS):
            if self.finished or len(self.items) >= self._page_size:
                break
            try:
                await self._step()
            except (ConnectorRateLimitError, ConnectorProviderUnavailableError):
                if step == 0:
                    raise
                break

    async def _step(self) -> None:
        ch = self.state["ch"]
        if ch is None:
            await self._open()
        elif ch["threads"]:
            await self._thread(ch)
        else:
            await self._history(ch)

    # -- channel ----------------------------------------------------------------------

    async def _open(self) -> None:
        channel_id = self.state["todo"][0]
        channel = await open_channel(
            self._client, channel_id, include_private=self._config.include_private
        )
        known = self.state["known"].get(channel_id)
        self.state["todo"] = self.state["todo"][1:]
        if channel is None:
            _logger.warning("connector.slack.channel_not_readable", channel_id=channel_id)
            if known is not None:
                self.deleted.extend(known)
                self.state["lost"] = True  # Older documents need a full pass.
            return
        self.state["seen"][channel_id] = {}
        # A channel chosen since the last run is read from the start of the history.
        oldest = self.state["history"] if known is None else self.state["window"]
        self.state["ch"] = {
            "id": channel.id,
            "name": channel.name,
            "private": channel.private,
            "oldest": oldest,
            "latest": next_day(ts_day(self.state["started_at"])),
            "restart": next_day(ts_day(self.state["started_at"])),
            "buffer": None,
            "threads": [],
            "replies": None,
            "days": [],
            "read": False,
        }

    def _close_when_read(self, ch: dict[str, Any]) -> None:
        if not ch["read"] or ch["threads"]:
            return
        known = self.state["known"].get(ch["id"])
        if known is not None:
            self._note_missing(ch, known)
        self.state["ch"] = None

    def _note_missing(self, ch: dict[str, Any], known: Collection[str]) -> None:
        seen = self.state["seen"][ch["id"]]
        missing = [item_id for item_id in known if item_id not in seen]
        if is_too_much_missing(len(missing), len(known)):
            self.state["lost"] = True  # Only a full pass may remove that much.
            return
        self.deleted.extend(missing)
        today = ts_day(self.state["started_at"])
        for day in days_from(ts_day(ch["oldest"]), today):
            if day.isoformat() not in ch["days"]:
                self.deleted.append(day_id(ch["id"], day))

    # -- messages ---------------------------------------------------------------------

    async def _history(self, ch: dict[str, Any]) -> None:
        waiting: Buffer = ()
        latest = ch["latest"]
        if ch["buffer"] is not None:
            stored = self._buffers.get(self._credential, ch["buffer"])
            if stored is None:
                latest = ch["restart"]
            else:
                waiting = stored
        messages, more = await history_page(
            self._client, ch["id"], ch["oldest"], latest, self._page_size
        )
        # Only now: a rate limit above must not lose what was read before it.
        self._drop(ch["buffer"])
        days: dict[date, list[Message]] = {}
        for message in waiting:
            days.setdefault(ts_day(message["ts"]), []).append(message)
        for message in messages:
            if has_thread(message):
                ch["threads"].append(message["ts"])
            elif not is_reply(message):
                days.setdefault(ts_day(message["ts"]), []).append(message)
        ch["buffer"] = None
        if more:
            # The oldest day of the page may go on, so it waits for the next page.
            open_day = ts_day(messages[-1]["ts"])
            ch["latest"], ch["restart"] = messages[-1]["ts"], next_day(open_day)
            ch["buffer"] = self._keep(tuple(days.pop(open_day, ())))
        ch["read"] = not more
        for day, found in days.items():
            self._emit_day(ch, day, found)
        self._close_when_read(ch)

    def _emit_day(self, ch: dict[str, Any], day: date, messages: list[Message]) -> None:
        document = day_document(_channel(ch), day.isoformat(), messages, self._directory)
        if document is not None:
            ch["days"].append(day.isoformat())
            self._emit_document(ch, document)
        self._emit_files(ch, messages)

    # -- threads ----------------------------------------------------------------------

    async def _thread(self, ch: dict[str, Any]) -> None:
        ts = ch["threads"][0]
        read: Buffer = ()
        cursor = None
        if ch["replies"] is not None:
            stored = self._buffers.get(self._credential, ch["replies"]["buffer"])
            if stored is not None:
                read, cursor = stored, ch["replies"]["cursor"]
        try:
            read, cursor = await replies_page(
                self._client, ch["id"], ts, cursor, read, self._page_size
            )
        except SlackContentError as exc:
            if exc.code != "thread_not_found":
                raise
            read, cursor = (), None  # Deleted since the history page.
        self._drop(ch["replies"] and ch["replies"]["buffer"])
        if cursor is not None:
            ch["replies"] = {"cursor": cursor, "buffer": self._keep(read)}
            return
        ch["replies"] = None
        ch["threads"] = ch["threads"][1:]
        document = thread_document(_channel(ch), ts, list(read), self._directory)
        if document is not None:
            self._emit_document(ch, document, anchor=ts)
        self._emit_files(ch, list(read), anchor=ts)
        self._close_when_read(ch)

    # -- results ----------------------------------------------------------------------

    def _emit_document(
        self, ch: dict[str, Any], document: Document, *, anchor: str | None = None
    ) -> None:
        self.texts[document.item_id] = document.text
        self.items[document.item_id] = document_item(self._origin, _channel(ch), document)
        if anchor is not None:  # Days are checked one by one, see _close_when_read.
            self._remember(ch, document.item_id, anchor)

    def _emit_files(
        self, ch: dict[str, Any], messages: list[Message], *, anchor: str | None = None
    ) -> None:
        for message in filter(is_human, messages):
            files = message.get("files")
            for raw in files if isinstance(files, list) else ():
                if readable_file(raw, self._max_file_bytes):
                    item = file_item(self._origin, _channel(ch), message, raw)
                    self.items[item.provider_item_id] = item
                    self._remember(ch, item.provider_item_id, anchor or message["ts"])

    def _remember(self, ch: dict[str, Any], item_id: str, anchor: str) -> None:
        """``anchor`` is the message in the history that leads to the item."""
        if anchor >= window_start(self.state["started_at"]):
            seen = self.state["seen"][ch["id"]]
            seen[item_id] = max(anchor, seen.get(item_id, ""))

    def _keep(self, messages: Buffer) -> str:
        token = uuid4().hex
        self._buffers.put(self._credential, token, messages)
        return token

    def _drop(self, token: str | None) -> None:
        if token is not None:
            self._buffers.pop(self._credential, token)


def _channel(ch: dict[str, Any]) -> Channel:
    return Channel(id=ch["id"], name=ch["name"], private=ch["private"])
