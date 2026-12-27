"""The chosen teams and folders of a connection.

A choice is ``team:<id>`` or ``folder:<team id>/<folder id>``; the team id lets the setup page
list the same team again. The link of a team page is accepted in place of ``team:<id>``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import ConnectorContentError

MAX_SOURCES = 50
_ID = re.compile(r"[0-9]{1,32}")
_KEY = re.compile(r"[0-9A-Za-z_-]{1,128}")
_CHOICE = re.compile(r"team:([0-9]{1,32})|folder:([0-9]{1,32})/([0-9]{1,32})")
_TEAM_PATH = re.compile(r"/files/(?:[^/]+/)?team/([0-9]{1,32})(?:/.*)?")


def is_figma_id(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def is_file_key(value: object) -> bool:
    return isinstance(value, str) and _KEY.fullmatch(value) is not None


@dataclass(frozen=True, order=True)
class Source:
    team_id: str
    # Empty: the whole team.
    folder_id: str = ""

    @property
    def key(self) -> str:
        if self.folder_id:
            return f"folder:{self.team_id}/{self.folder_id}"
        return f"team:{self.team_id}"


def team_of_link(text: str) -> str | None:
    """The team id in the address of a team page. The address itself is never opened."""
    try:
        parts = urlsplit(text.strip())
    except ValueError:
        return None
    if parts.scheme != "https" or parts.netloc.lower() not in ("www.figma.com", "figma.com"):
        return None
    match = _TEAM_PATH.fullmatch(parts.path)
    return match.group(1) if match else None


def parse_source(value: object) -> Source:
    text = str(value).strip()
    if match := _CHOICE.fullmatch(text):
        return Source(match.group(1) or match.group(2), match.group(3) or "")
    if team_id := team_of_link(text):
        return Source(team_id)
    raise ConnectorContentError("A chosen Figma team or folder is not valid. Choose it again.")


def chosen_sources(credential: dict[str, Any]) -> list[Source]:
    """Whole teams first, so a folder inside one of them keeps its place there."""
    raw = credential.get("sources") or []
    if not isinstance(raw, list):
        raise ConnectorContentError("The Figma teams and folders must be a list.")
    found = {parse_source(value) for value in raw}
    return sorted(found, key=lambda source: (bool(source.folder_id), source))


@dataclass(frozen=True)
class FigmaConfig:
    sources: tuple[Source, ...]
    include_comments: bool

    def fingerprint(self) -> str:
        return hash_dict([[source.key for source in self.sources], self.include_comments])


def parse_config(credential: dict[str, Any], provider_source_id: str | None) -> FigmaConfig:
    """``provider_source_id`` (a job bound to one source) wins over the chosen list."""
    sources = (
        [parse_source(provider_source_id)] if provider_source_id else chosen_sources(credential)
    )
    # An empty list must never mean "everything".
    if not sources:
        raise ConnectorContentError("Choose at least one Figma team or folder.")
    if len(sources) > MAX_SOURCES:
        raise ConnectorContentError(f"Choose at most {MAX_SOURCES} Figma teams and folders.")
    comments = credential.get("include_comments", True)
    if not isinstance(comments, bool):
        raise ConnectorContentError("The Figma setting for comments must be on or off.")
    return FigmaConfig(tuple(sources), comments)
