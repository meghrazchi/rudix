"""The connection's settings, read from the decrypted credential."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
)

DEFAULT_HISTORY_MONTHS = 12
MAX_HISTORY_MONTHS = 60
CHANNEL_ID = re.compile(r"[CG][A-Z0-9]{2,63}")


class SlackSetupError(ConnectorContentError):
    """An admin has to change something; the message says what and names no content."""


@dataclass(frozen=True)
class SlackConfig:
    token: str
    team_id: str | None
    channel_ids: tuple[str, ...]
    include_private: bool
    history_months: int
    include_files: bool

    @classmethod
    def read(cls, credential: Mapping[str, Any]) -> SlackConfig:
        token = str(credential.get("access_token") or "").strip()
        if not token:
            raise ConnectorAuthError("The Slack credential has no access token.")
        months = credential.get("history_months")
        if isinstance(months, bool) or not isinstance(months, int):
            months = DEFAULT_HISTORY_MONTHS
        raw = credential.get("channel_ids")
        ids = [str(value).strip() for value in raw] if isinstance(raw, list | tuple) else []
        return cls(
            token=token,
            team_id=str(credential.get("team_id") or "").strip() or None,
            channel_ids=tuple(dict.fromkeys(value for value in ids if value)),
            include_private=credential.get("include_private_channels") is True,
            history_months=min(max(months, 1), MAX_HISTORY_MONTHS),
            include_files=credential.get("include_files") is not False,
        )

    def selection(self, provider_source_id: str | None) -> list[str]:
        """The channels of this run. An empty choice is an error, never "everything"."""
        chosen = [provider_source_id] if provider_source_id else list(self.channel_ids)
        if not chosen:
            raise SlackSetupError("Choose at least one Slack channel for this connection.")
        if not all(CHANNEL_ID.fullmatch(value) for value in chosen):
            raise SlackSetupError(
                "A chosen Slack channel id is not valid. Ids start with C or G; "
                "direct messages cannot be synced."
            )
        return chosen
