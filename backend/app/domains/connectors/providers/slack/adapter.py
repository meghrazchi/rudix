"""Slack adapter: channel threads, days, and files of one workspace.

Credential values used: ``access_token`` (bot token), ``team_id`` (from sign-in), and the
settings of ``registration.py``. See ``walk.py`` for cursors and change detection.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from copy import deepcopy
from datetime import UTC, date, datetime
from typing import Any

import httpx

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.connectors.providers.slack.access import (
    channel_readers,
    is_direct_message,
    is_private,
    own_account,
)
from app.domains.connectors.providers.slack.client import (
    Patience,
    SlackClient,
    SlackPermissionError,
    Sleep,
    next_cursor,
    rows,
)
from app.domains.connectors.providers.slack.config import (
    CHANNEL_ID,
    SlackConfig,
    SlackSetupError,
)
from app.domains.connectors.providers.slack.directory import Directory
from app.domains.connectors.providers.slack.normalizer import (
    Origin,
    channel_source,
    day_document,
    file_name,
    readable_file,
    thread_document,
)
from app.domains.connectors.providers.slack.timeline import (
    day_start,
    history_start,
    next_day,
)
from app.domains.connectors.providers.slack.walk import (
    STATE_VERSION,
    Buffer,
    Walk,
    can_continue,
    has_thread,
    history_page,
    is_reply,
    is_state,
    new_state,
    open_channel,
    replies_page,
)
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    DeltaItem,
    DeltaPage,
    ItemPage,
    SourcePage,
)

_MAX_PAGE_SIZE = 200
_MEMBER_PAGE = 900
_DISCOVERY_CALLS = 5
_SITE_HOST = re.compile(r"[a-z0-9-]+(\.enterprise)?\.slack\.com")
_ITEM_ID = re.compile(
    r"(?P<kind>thread|day|file):(?P<channel>[CG][A-Z0-9]{2,63})"
    r":(?P<part>\d{10}\.\d{6}|\d{4}-\d{2}-\d{2}|F[A-Z0-9]{2,63})"
)
_logger = get_logger("connectors.slack")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _site(url: object) -> str | None:
    """The workspace address for links, when it is really one of Slack's."""
    if not isinstance(url, str):
        return None
    host = url.removeprefix("https://").rstrip("/")
    return f"https://{host}" if _SITE_HOST.fullmatch(host) and url != host else None


class SlackConnectorAdapter(ConnectorProviderAdapter):
    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = _utc_now,
        sleep: Sleep | None = None,
    ) -> None:
        self._transport = transport
        self._now = now
        self._sleep = sleep
        # Values that are costly to read twice. Each can vanish and is then read again.
        self._names: ScopedMemory[Directory] = ScopedMemory(max_entries=50)
        self._people: ScopedMemory[Directory] = ScopedMemory(max_entries=50, ttl_seconds=240)
        self._buffers: ScopedMemory[Buffer] = ScopedMemory(ttl_seconds=7200)
        self._texts: ScopedMemory[str] = ScopedMemory(ttl_seconds=7200)
        # Documents that are read again after a rate limit: messages so far, and where to go on.
        self._progress: ScopedMemory[tuple[Buffer, str | None]] = ScopedMemory(ttl_seconds=7200)

    def _client(self, config: SlackConfig, *, patient: bool = False) -> SlackClient:
        patience = None
        if patient:
            patience = Patience(sleep=self._sleep) if self._sleep else Patience()
        return SlackClient(config.token, transport=self._transport, patience=patience)

    # -- sync -------------------------------------------------------------------------

    async def list_items(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> ItemPage:
        config = SlackConfig.read(decrypted_credential)
        channels = config.selection(provider_source_id)
        client = self._client(config)
        if is_state(cursor, "full"):
            state = deepcopy(cursor)
        else:
            state = await self._start("full", config, client, channels, None)
        origin = _origin(state, organization_id, connection_id, external_source_id)
        walk = await self._walk(state, config, decrypted_credential, client, origin, page_size)
        if walk is None:
            return ItemPage(items=[])
        # The end is a page of its own: its cursor, which holds what was seen, is what the
        # engine keeps for the next change run.
        return ItemPage(items=list(walk.items.values()), next_cursor=walk.state, has_more=True)

    async def delta_sync(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> DeltaPage:
        config = SlackConfig.read(decrypted_credential)
        channels = config.selection(provider_source_id)
        client = self._client(config)
        if is_state(cursor, "delta"):
            state = deepcopy(cursor)
        elif not can_continue(cursor):
            return DeltaPage(full_pass_needed=True)
        else:
            state = await self._start("delta", config, client, channels, cursor)
        origin = _origin(state, organization_id, connection_id, external_source_id)
        walk = await self._walk(state, config, decrypted_credential, client, origin, page_size)
        if walk is None:  # Every channel was read before this call.
            return DeltaPage(next_cursor=_last_cursor(state), full_pass_needed=state["lost"])
        changes = {item_id: DeltaItem(item_id, is_deleted=True) for item_id in walk.deleted}
        changes |= {key: DeltaItem(key, item=item) for key, item in walk.items.items()}
        if walk.finished:
            return DeltaPage(
                items=list(changes.values()),
                next_cursor=_last_cursor(walk.state),
                full_pass_needed=walk.state["lost"],
            )
        return DeltaPage(items=list(changes.values()), next_cursor=walk.state, has_more=True)

    async def _start(
        self,
        mode: str,
        config: SlackConfig,
        client: SlackClient,
        channels: list[str],
        previous: dict[str, Any] | None,
    ) -> dict[str, Any]:
        team_id, site = await _workspace(client, config)
        now = self._now()
        state = new_state(
            mode,
            now=now,
            channels=channels,
            history=history_start(now, config.history_months),
            previous=previous,
        )
        return {**state, "team": team_id, "site": site}

    async def _walk(
        self,
        state: dict[str, Any],
        config: SlackConfig,
        credential: dict[str, Any],
        client: SlackClient,
        origin: Origin,
        page_size: int,
    ) -> Walk | None:
        if state["ch"] is None and not state["todo"]:
            return None
        walk = Walk(
            state,
            client=client,
            config=config,
            origin=origin,
            directory=await _load(self._names, credential, client, origin.team_id),
            credential=credential,
            buffers=self._buffers,
            page_size=min(max(page_size, 1), _MAX_PAGE_SIZE),
            max_file_bytes=_max_file_bytes(),
        )
        await walk.run()
        # The engine asks for these texts next: the same bytes the hashes were made from.
        for item_id, text in walk.texts.items():
            self._texts.put(credential, item_id, text)
        return walk

    # -- content ----------------------------------------------------------------------

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        config = SlackConfig.read(decrypted_credential)
        match = _ITEM_ID.fullmatch(provider_item_id)
        if match is None:
            return None
        client = self._client(config)
        if match["kind"] == "file":
            return await self._file(client, config, match["channel"], match["part"])
        text = self._texts.pop(decrypted_credential, provider_item_id)
        if text is None:
            text = await self._read_again(client, config, decrypted_credential, match)
        return text.encode(), "slack.txt", "text/plain"

    async def _read_again(
        self,
        client: SlackClient,
        config: SlackConfig,
        credential: dict[str, Any],
        match: re.Match[str],
    ) -> str:
        channel = await open_channel(
            client, match["channel"], include_private=config.include_private
        )
        if channel is None:
            raise ConnectorPermissionError("The Slack channel can no longer be read.")
        team_id, _ = await _workspace(client, config)
        directory = await _load(self._names, credential, client, team_id)
        thread, part = match["kind"] == "thread", match["part"]
        read, position = self._progress.pop(credential, match[0]) or ((), None)
        more = True
        while more:
            try:
                if thread:
                    read, position = await replies_page(
                        client, channel.id, part, position, read, _MAX_PAGE_SIZE
                    )
                    more = position is not None
                else:
                    day = date.fromisoformat(part)
                    latest = position or next_day(day)
                    page, more = await history_page(
                        client, channel.id, day_start(day), latest, _MAX_PAGE_SIZE
                    )
                    read += tuple(m for m in page if not has_thread(m) and not is_reply(m))
                    position = page[-1]["ts"] if more else None
            except ConnectorRateLimitError:
                # The engine asks again later. Starting over each time would never end.
                self._progress.put(credential, match[0], (read, position))
                raise
        build = thread_document if thread else day_document
        document = build(channel, part, list(read), directory)
        if document is None:
            raise ConnectorContentError("The Slack messages no longer exist.")
        return document.text

    async def _file(
        self, client: SlackClient, config: SlackConfig, channel_id: str, raw_id: str
    ) -> tuple[bytes, str, str]:
        raw = (await client.call("files.info", file=raw_id)).get("file")
        if not isinstance(raw, dict) or not readable_file(raw, _max_file_bytes()):
            raise ConnectorContentError("The Slack file is not in a format Rudix reads.")
        places = [raw.get("channels")]
        if config.include_private:
            places.append(raw.get("groups"))
        if not any(isinstance(place, list) and channel_id in place for place in places):
            raise ConnectorPermissionError("The Slack file is no longer shared in its channel.")
        content, kind = await client.download(
            raw.get("url_private_download") or raw.get("url_private"),
            max_bytes=_max_file_bytes(),
        )
        if kind == "text/html":  # Slack shows its sign-in page when access is missing.
            raise ConnectorPermissionError("Slack did not allow the file download.")
        return content, file_name(raw), raw["mimetype"]

    # -- access -----------------------------------------------------------------------

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        """The readers of each channel. A channel that is gone or not allowed has none."""
        config = SlackConfig.read(decrypted_credential)
        client = self._client(config, patient=True)
        result: list[GroupMembers] = []
        open_channels: list[tuple[str, bool]] = []
        for channel_id in dict.fromkeys(group_ids):
            if CHANNEL_ID.fullmatch(channel_id) is None:
                continue
            try:
                raw = await _channel_for_access(client, channel_id)
            except _NOT_READ as exc:
                _log_group(channel_id, exc)
                continue
            private = raw is None or is_private(raw)
            if raw is None or is_direct_message(raw) or (private and not config.include_private):
                result.append(GroupMembers(group_id=channel_id))
            else:
                open_channels.append((channel_id, private))
        if not open_channels:
            return result
        try:
            team_id, _ = await _workspace(client, config)
            directory = await _load(self._people, decrypted_credential, client, team_id)
        except _NOT_READ as exc:
            _log_group(None, exc)
            return result
        for channel_id, private in open_channels:
            try:
                members = await client.listing(
                    "conversations.members", "members", _MEMBER_PAGE, channel=channel_id
                )
            except _NOT_READ as exc:
                _log_group(channel_id, exc)
                continue
            result.append(
                channel_readers(
                    channel_id,
                    private=private,
                    member_ids=[str(member) for member in members],
                    directory=directory,
                )
            )
        return result

    # -- setup ------------------------------------------------------------------------

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        config = SlackConfig.read(decrypted_credential)
        return own_account(
            await self._client(config).call("openid.connect.userInfo"), team_id=config.team_id
        )

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """The channels an admin can choose, without archived ones."""
        config = SlackConfig.read(decrypted_credential)
        client = self._client(config)
        types = "public_channel" + (",private_channel" if config.include_private else "")
        wanted = (query or "").strip().lstrip("#").lower()
        limit = min(max(page_size, 1), _MAX_PAGE_SIZE)
        found: list[ExternalSource] = []
        for call in range(_DISCOVERY_CALLS):
            try:
                data = await client.call(
                    "conversations.list",
                    types=types,
                    exclude_archived="true",
                    # A search looks through larger pages, because it keeps few of the rows.
                    limit=_MAX_PAGE_SIZE if wanted else limit,
                    cursor=cursor,
                )
            except ConnectorRateLimitError:
                if call == 0:
                    raise
                break
            for raw in rows("conversations.list", data, "channels"):
                source = channel_source(raw, include_private=config.include_private)
                if source is not None and wanted in source.name.lower():
                    found.append(source)
            cursor = next_cursor(data)
            if cursor is None or len(found) >= limit:
                break
        return SourcePage(sources=found, next_cursor=cursor)


_NOT_READ = (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)


async def _load(
    memory: ScopedMemory[Directory], credential: dict[str, Any], client: SlackClient, team_id: str
) -> Directory:
    """The people of the workspace. A rate limit keeps what was read for the next call."""
    directory = memory.get(credential, team_id)
    if directory is None:
        directory = Directory(team_id)
        memory.put(credential, team_id, directory)
    await directory.load(client)
    return directory


def _log_group(channel_id: str | None, exc: Exception) -> None:
    _logger.warning(
        "connector.slack.readers_not_read", channel_id=channel_id, error=type(exc).__name__
    )


def _max_file_bytes() -> int:
    return settings.max_upload_size_mb * 1024 * 1024


def _origin(
    state: dict[str, Any],
    organization_id: str,
    connection_id: str,
    external_source_id: str | None,
) -> Origin:
    return Origin(
        organization_id=organization_id,
        connection_id=connection_id,
        external_source_id=external_source_id,
        team_id=state["team"],
        site=state["site"],
    )


def _last_cursor(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "v": STATE_VERSION,
        "mode": "done",
        "started_at": state["started_at"],
        "seen": state["seen"],
    }


async def _workspace(client: SlackClient, config: SlackConfig) -> tuple[str, str | None]:
    """The workspace the token belongs to, which must be the one that was connected."""
    data = await client.call("auth.test")
    team_id = data.get("team_id")
    if not isinstance(team_id, str) or not team_id.startswith("T"):
        raise SlackSetupError("Install the Slack app in one workspace, not in an organization.")
    if config.team_id is not None and config.team_id != team_id:
        raise ConnectorAuthError("The Slack token belongs to another workspace.")
    return team_id, _site(data.get("url"))


async def _channel_for_access(client: SlackClient, channel_id: str) -> dict[str, Any] | None:
    """The channel, or None when Slack says the app cannot see it: then nobody keeps access."""
    try:
        data = await client.call("conversations.info", channel=channel_id)
    except SlackPermissionError as exc:
        if exc.code in ("channel_not_found", "missing_scope"):
            return None
        raise
    raw = data.get("channel")
    if not isinstance(raw, dict) or raw.get("id") != channel_id:
        raise ConnectorProviderUnavailableError("Unexpected answer of conversations.info.")
    return raw
