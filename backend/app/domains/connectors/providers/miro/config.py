"""The settings of a Miro connection. One sign-in belongs to one team."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlsplit

from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
)

MAX_BOARDS = 100
DEFAULT_MAX_MB = 25
MAX_MB = 100
_BOARD_ID = re.compile(r"[A-Za-z0-9_=-]{1,64}")
_NUMBER = re.compile(r"[0-9]{1,32}")
_BOARD_PATH = re.compile(r"/app/board/([^/]+)/?")


def is_board_id(value: object) -> bool:
    return isinstance(value, str) and _BOARD_ID.fullmatch(value) is not None


def is_number(value: object) -> bool:
    """Ids of teams, organizations, people, and items are digits."""
    return isinstance(value, str) and _NUMBER.fullmatch(value) is not None


def parse_board(value: object) -> str:
    """A board id, or the link of a board. The link is never opened."""
    text = str(value).strip()
    if text.startswith("https://"):
        try:
            parts = urlsplit(text)
        except ValueError:
            parts = None
        if parts and parts.netloc.lower() in ("miro.com", "www.miro.com"):
            match = _BOARD_PATH.fullmatch(parts.path)
            text = unquote(match.group(1)) if match else ""
    if not is_board_id(text):
        raise ConnectorContentError("A chosen Miro board is not valid. Choose it again.")
    return text


def team_id_of(credential: dict[str, Any]) -> str:
    team = str(credential.get("team_id") or "")
    if not is_number(team):
        raise ConnectorAuthError("The Miro sign-in does not name a team. Sign in again.")
    return team


@dataclass(frozen=True)
class MiroConfig:
    team_id: str
    boards: tuple[str, ...]
    include_documents: bool
    max_bytes: int

    def fingerprint(self) -> str:
        return hash_dict([self.team_id, list(self.boards), self.include_documents, self.max_bytes])


def parse_config(credential: dict[str, Any], provider_source_id: str | None = None) -> MiroConfig:
    """``provider_source_id`` (a job bound to one board) wins over the chosen list."""
    raw = [provider_source_id] if provider_source_id else credential.get("boards") or []
    if not isinstance(raw, list):
        raise ConnectorContentError("The Miro boards must be a list.")
    boards = tuple(sorted({parse_board(value) for value in raw}))
    # An empty list must never mean "everything".
    if not boards:
        raise ConnectorContentError("Choose at least one Miro board.")
    if len(boards) > MAX_BOARDS:
        raise ConnectorContentError(f"Choose at most {MAX_BOARDS} Miro boards.")
    documents = credential.get("include_documents", True)
    if not isinstance(documents, bool):
        raise ConnectorContentError("The Miro setting for files on boards must be on or off.")
    size = credential.get("max_file_size_mb", DEFAULT_MAX_MB)
    if not isinstance(size, int) or isinstance(size, bool) or not 1 <= size <= MAX_MB:
        raise ConnectorContentError(f"The largest file size must be between 1 and {MAX_MB} MB.")
    return MiroConfig(team_id_of(credential), boards, documents, size * 1024 * 1024)
