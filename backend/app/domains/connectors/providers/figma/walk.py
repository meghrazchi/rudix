"""One pass over the chosen teams and folders, a few files per step.

Figma sends a folder's whole list in one answer and has no change log, so a full pass and a
delta walk the same lists. They differ in two points: a delta asks for comments only where new
ones are likely, and it knows what the pass before it saw, so it can name what is gone.

The cursor holds ids only: ``todo`` (folders to open), ``at`` (the open folder and the last file
key handled in it), ``seen``, and in a delta ``known``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.domains.connectors.providers.figma.client import (
    FigmaClient,
    FigmaNotFoundError,
    rows,
)
from app.domains.connectors.providers.figma.config import (
    MAX_SOURCES,
    FigmaConfig,
    is_figma_id,
    is_file_key,
)
from app.domains.connectors.providers.figma.documents import (
    comments_text,
    latest,
    parse_time,
    read_comments,
)
from app.domains.connectors.providers.figma.normalizer import (
    SyncScope,
    comments_id,
    comments_item,
    file_id,
    file_item,
    file_name,
    folder_id,
    folder_item,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

FILES_PER_STEP = 100
# One call each; files whose comments are not asked about cost nothing.
COMMENTS_PER_STEP = 10
# What was seen travels in the cursor, so it must stay small.
MAX_SEEN = 6000
# Comments are mostly written while a file is worked on; a full pass reads all of them.
RECENT = timedelta(days=30)

# Hash and time of a file's comments; None: it has none. A limit in the middle of a step repeats
# the step, and the files done before it are not asked about again.
CommentMemory = ScopedMemory[tuple[str, datetime] | tuple[()]]


@dataclass
class Step:
    """What one step found: live items, and ids of items that are certainly gone."""

    items: list[NormalizedExternalItem] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)


def new_state(phase: str, config: FigmaConfig, started: str) -> dict[str, Any]:
    return {
        "phase": phase,
        "cfg": config.fingerprint(),
        "started": started,
        # [kind, id, id of the parent folder]; "root" folders were chosen by an administrator.
        "todo": [
            ["root", source.folder_id, ""] if source.folder_id else ["team", source.team_id, ""]
            for source in config.sources[:MAX_SOURCES]
        ],
        "at": None,
        "seen": [],
    }


def is_finished(state: dict[str, Any]) -> bool:
    return not state["todo"] and state["at"] is None


@dataclass
class Walk:
    client: FigmaClient
    config: FigmaConfig
    scope: SyncScope
    memory: CommentMemory
    credential: dict[str, Any]
    state: dict[str, Any]
    # Only in a delta: what the pass before saw.
    known: frozenset[str] | None = None

    async def step(self, limit: int) -> Step:
        """Advance ``state`` by one team or by some files of one folder."""
        if self.state["at"] is None:
            kind, figma_id, parent = self.state["todo"].pop(0)
            if kind == "team":
                await self._open_team(figma_id)
                return Step()
            if folder_id(figma_id) in self.state["seen"]:
                return Step()  # chosen by itself and as part of its team
            self.state["at"] = [kind, figma_id, parent, ""]
            if kind == "root":
                # The cursor, with the start of the pass, is stored before anything is asked:
                # after a limit the comments read so far are found again.
                return Step()
        return await self._files(min(max(limit, 1), FILES_PER_STEP))

    # -- lists ---------------------------------------------------------------------------

    async def _open_team(self, team_id: str) -> None:
        try:
            data = await self.client.get(f"/v2/teams/{team_id}/folders")
        except (ConnectorPermissionError, FigmaNotFoundError) as exc:
            # Going on without it would remove everything in it, perhaps by mistake.
            raise ConnectorPermissionError(
                "A chosen Figma team is missing, or this account may not open it."
            ) from exc
        self._add_folders(data, "")

    def _add_folders(self, data: dict[str, Any], parent: str) -> None:
        found = [str(row.get("id") or "") for row in rows(data, "folders")]
        if not all(is_figma_id(entry) for entry in found):
            raise ConnectorProviderUnavailableError("The answer of Figma has a folder without id.")
        # Next in line, so that few folders wait at the same time.
        self.state["todo"][:0] = [["folder", entry, parent] for entry in sorted(found)]
        self._check_size()

    def _check_size(self) -> None:
        if len(self.state["seen"]) + len(self.state["todo"]) > MAX_SEEN:
            raise ConnectorContentError(
                f"More than {MAX_SEEN} Figma files and folders are chosen. Choose fewer folders "
                "for this connection."
            )

    async def _files(self, limit: int) -> Step:
        kind, figma_id, parent, after = self.state["at"]
        try:
            data = await self.client.get(f"/v2/folders/{figma_id}/files")
            inner = None if after else await self.client.get(f"/v2/folders/{figma_id}/folders")
        except (ConnectorPermissionError, FigmaNotFoundError) as exc:
            if kind == "root":
                raise ConnectorPermissionError(
                    "A chosen Figma folder is missing, or this account may not open it."
                ) from exc
            # Deleted or closed since its parent was listed: what is in it goes away.
            self.state["at"] = None
            return Step()
        files = sorted(rows(data, "files"), key=lambda row: str(row.get("key")))
        if not all(is_file_key(row.get("key")) for row in files):
            raise ConnectorProviderUnavailableError("The answer of Figma has a file without key.")
        step = Step()
        if inner is not None:
            step.items.append(folder_item(self.scope, figma_id, data.get("name"), parent or None))
            self._see(folder_id(figma_id))
            self._add_folders(inner, figma_id)
        # By key and not by position: a file deleted meanwhile must not hide another one.
        left = [row for row in files if str(row["key"]) > after]
        self.state["at"] = None
        asked = 0
        for number, row in enumerate(left, 1):
            asked += await self._file(row, figma_id, step)
            if number < len(left) and (number == limit or asked == COMMENTS_PER_STEP):
                self.state["at"] = [kind, figma_id, parent, str(row["key"])]
                break
        return step

    def _see(self, item_id: str) -> None:
        if item_id not in self.state["seen"]:
            self.state["seen"].append(item_id)
            self._check_size()

    # -- one file ------------------------------------------------------------------------

    async def _file(self, row: dict[str, Any], parent: str, step: Step) -> bool:
        """Whether the comments were asked for."""
        key = str(row["key"])
        step.items.append(file_item(self.scope, row, parent))
        self._see(file_id(key))
        if not self.config.include_comments or not self._may_have_new_comments(row):
            return False
        found = await self._comments(row)
        if found:
            text_hash, updated_at = found
            step.items.append(
                comments_item(self.scope, row, text_hash=text_hash, updated_at=updated_at)
            )
        else:
            step.gone.append(comments_id(key))
        return True

    def _may_have_new_comments(self, row: dict[str, Any]) -> bool:
        if self.known is None or file_id(str(row["key"])) not in self.known:
            return True
        modified = parse_time(row.get("last_modified"))
        started = datetime.fromisoformat(self.state["started"])
        return modified is None or modified > started - RECENT

    async def _comments(self, row: dict[str, Any]) -> tuple[str, datetime] | tuple[()]:
        key = str(row["key"])
        place = (self.state["started"], key)
        if (kept := self.memory.get(self.credential, place)) is not None:
            return kept
        found: tuple[str, datetime] | tuple[()] = ()
        try:
            comments = await read_comments(self.client, key)
        except (ConnectorContentError, ConnectorPermissionError):
            comments = []  # one file without readable comments does not stop the others
        if comments:
            found = (hash_text(comments_text(file_name(row), comments)), latest(comments))
        self.memory.put(self.credential, place, found)
        return found
