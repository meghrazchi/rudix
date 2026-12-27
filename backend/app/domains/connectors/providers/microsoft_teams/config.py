"""The connection's settings and the ids used in items, sources, and cursors. No I/O."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.domains.connectors.services.provider_adapter import ConnectorContentError

MAX_CHANNELS = 100
MAX_HISTORY_MONTHS = 120
DEFAULT_HISTORY_MONTHS = 12
_DAYS_PER_MONTH = 31

TEAM_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# Chats end in ``@thread.v2`` or ``@unq.gbl.spaces`` and must never match.
_CHANNEL_ID = re.compile(r"19:[A-Za-z0-9_-]{1,200}@thread\.(?:tacv2|skype)")
_MESSAGE_ID = re.compile(r"[0-9]{1,32}")


@dataclass(frozen=True)
class ChannelRef:
    """One channel, written ``<team id>/<channel id>``."""

    team_id: str
    channel_id: str

    @property
    def key(self) -> str:
        return f"{self.team_id}/{self.channel_id}"

    def item_id(self, message_id: str) -> str:
        return f"{self.key}/{message_id}"


def parse_channel(value: object) -> ChannelRef | None:
    team_id, _, channel_id = str(value or "").strip().partition("/")
    team_id = team_id.lower()
    if TEAM_ID.fullmatch(team_id) and _CHANNEL_ID.fullmatch(channel_id):
        return ChannelRef(team_id, channel_id)
    return None


def parse_item_id(value: str) -> tuple[ChannelRef, str] | None:
    key, _, message_id = value.strip().rpartition("/")
    channel = parse_channel(key)
    if channel is None or not is_message_id(message_id):
        return None
    return channel, message_id


def is_message_id(value: object) -> bool:
    return isinstance(value, str) and _MESSAGE_ID.fullmatch(value) is not None


def chosen_channels(credential: dict[str, Any], provider_source_id: str | None) -> list[ChannelRef]:
    """The channels to read. Raises when none is chosen: a pass that reads nothing would
    otherwise count as complete and remove every synced thread."""
    raw: Any = [provider_source_id] if provider_source_id else credential.get("channel_ids")
    if isinstance(raw, str):
        raw = [part for part in raw.replace("\n", ",").split(",") if part.strip()]
    if not isinstance(raw, list) or not raw:
        raise ConnectorContentError("Choose at least one Microsoft Teams channel to sync")
    channels: dict[str, ChannelRef] = {}
    for value in raw:
        channel = parse_channel(value)
        if channel is None:
            raise ConnectorContentError(
                "A Microsoft Teams channel setting is not in the form <team id>/<channel id>"
            )
        channels[channel.key] = channel
    if len(channels) > MAX_CHANNELS:
        raise ConnectorContentError(f"At most {MAX_CHANNELS} Microsoft Teams channels are allowed")
    # One fixed order: stored positions count channels, whatever order an admin picks them in.
    return [channels[key] for key in sorted(channels)]


def history_cutoff(credential: dict[str, Any], now: datetime) -> datetime:
    """Threads without activity since this time are not read."""
    raw = credential.get("history_months")
    if raw is None or raw == "":
        raw = DEFAULT_HISTORY_MONTHS
    try:
        months = int(raw)
    except (TypeError, ValueError):
        months = 0
    if not 1 <= months <= MAX_HISTORY_MONTHS:
        raise ConnectorContentError(f"history_months must be between 1 and {MAX_HISTORY_MONTHS}")
    return now - timedelta(days=months * _DAYS_PER_MONTH)
