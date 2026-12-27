"""Files of a repository: which are synced, and what changed between two commits.

Bitbucket names no id of a file's content, so each wanted file is read when it is listed and its
hash is taken from the text. A full pass lists the folders of one commit. A delta asks for the paths
that differ between the last synced commit and the current one, and looks at each of them in the
current one: this finds every addition, change, and deletion, also after a force push, and does
not depend on which side of the comparison Bitbucket calls old.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.bitbucket.client import (
    PAGE_SIZE,
    BitbucketClient,
    BitbucketNotFoundError,
    BitbucketStatusError,
    BitbucketTimeoutError,
    BitbucketTooLargeError,
    BitbucketUnreadableError,
    as_object,
    is_plain_path,
    repository_path,
    source_path,
)
from app.domains.connectors.providers.bitbucket.normalizer import is_short_enough
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

MAX_FILE_BYTES = 2 * 1024 * 1024
# A new list page is asked for only below the first number, a file is read only below the second:
# thirty slow answers must fit in the time of one call of the engine.
MAX_CALLS_BEFORE_LIST = 10
MAX_CALLS_BEFORE_FILE = 24
# Levels of folders in one list. Bitbucket answers 555 when that is too much work.
MAX_DEPTH = 10
MAX_WAITING_FOLDERS = 5000
_DIFF_PAGE_SIZE = 500
# "binary" is left out: Bitbucket calls it a guess, and the text is checked anyway.
_NO_TEXT = frozenset({"link", "subrepository", "lfs"})
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_TEXT = frozenset({"md", "markdown", "mdx", "txt", "text", "rst", "adoc", "asciidoc"})
_TEXT_NAMES = frozenset({"readme", "changelog", "contributing"})
_SOURCE = frozenset(
    {
        "bash", "c", "cc", "cpp", "cs", "css", "dart", "ex", "exs", "go", "gradle", "graphql",
        "h", "hpp", "html", "java", "js", "jsx", "kt", "kts", "lua", "m", "php", "pl", "proto",
        "ps1", "py", "r", "rb", "rs", "scala", "scss", "sh", "sol", "sql", "svelte", "swift",
        "tf", "toml", "ts", "tsx", "vue", "yaml", "yml",
    }
)  # fmt: skip
_THIRD_PARTY = frozenset(
    {"node_modules", "bower_components", "vendor", "third_party", "site-packages", ".venv"}
)
_LFS_POINTER = b"version https://git-lfs.github.com/spec/"


class CommitLostError(Exception):
    """The earlier commit cannot be compared any more; all files have to be read again."""


@dataclass(frozen=True)
class FileChange:
    path: str
    text: bytes | None  # None: there is no such file, or none with text
    refused: bool = False  # it is there, but Bitbucket does not hand it out


Position = dict[str, Any]


def is_wanted(path: str, *, include_source_code: bool) -> bool:
    *folders, name = path.lower().split("/")
    if not is_plain_path(path) or not is_short_enough(path) or _THIRD_PARTY.intersection(folders):
        return False
    stem, dot, suffix = name.rpartition(".")
    if not dot:
        return name in _TEXT_NAMES
    if suffix in _TEXT:
        return True
    return include_source_code and suffix in _SOURCE and not stem.endswith(".min")


def _entry_path(entry: Mapping[str, Any]) -> str:
    path = entry.get("path")
    if not isinstance(path, str) or not path:
        raise ConnectorContentError("Bitbucket sent a file list without its fields")
    return path


def _may_hold_text(entry: Mapping[str, Any]) -> bool:
    """What the entry itself says; a missing size is checked while reading."""
    attributes, size = entry.get("attributes"), entry.get("size")
    return (
        entry.get("type") == "commit_file"
        and not _NO_TEXT.intersection(attributes if isinstance(attributes, list) else ())
        and not (isinstance(size, int) and not 0 < size <= MAX_FILE_BYTES)
    )


async def read_text(client: BitbucketClient, key: str, commit: str, path: str) -> bytes | None:
    """The bytes of a text file; None for one that holds no text or too much."""
    try:
        content = await client.get_raw(source_path(key, commit, path), max_bytes=MAX_FILE_BYTES)
    except BitbucketTooLargeError:
        return None
    except BitbucketStatusError as exc:
        if exc.status in _REDIRECTS:  # large file storage, on another host
            return None
        raise BitbucketUnreadableError("Bitbucket does not hand out this file") from exc
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not content.strip() or b"\x00" in content or content.startswith(_LFS_POINTER):
        return None
    return content


async def _read_listed(client: BitbucketClient, key: str, commit: str, path: str) -> FileChange:
    """A file that is known to be there: a refusal of it alone is no deletion."""
    try:
        return FileChange(path, await read_text(client, key, commit, path))
    except BitbucketUnreadableError:
        return FileChange(path, None, refused=True)
    except ConnectorPermissionError:
        # Raises when the whole repository was closed.
        await client.get_object(repository_path(key, "commit", commit))
        return FileChange(path, None, refused=True)


async def listed_files(
    client: BitbucketClient,
    key: str,
    commit: str,
    at: Position,
    *,
    limit: int,
    include_source_code: bool,
) -> tuple[list[FileChange], Position | None]:
    """The next files of a commit and the position after them; None at the end."""
    folders: list[str] = list(at.get("folders", [""]))
    depth: int = at.get("depth", MAX_DEPTH)
    next_url: str | None = at.get("next")
    skip: int = at.get("skip", 0)
    found: list[FileChange] = []
    while folders and not found and client.calls < MAX_CALLS_BEFORE_LIST:
        folder = folders[0]
        try:
            page = await client.get_page(
                source_path(key, commit, folder),
                {"max_depth": depth, "pagelen": PAGE_SIZE},
                next_url=next_url,
            )
        except BitbucketTimeoutError:
            if depth == 1:
                raise
            # Begin this folder again with fewer levels; what waits below it is found again.
            below = f"{folder}/" if folder else ""
            folders = [folder, *(name for name in folders[1:] if not name.startswith(below))]
            depth, next_url, skip = depth // 2, None, 0
            continue
        limit_level = depth + (folder.count("/") + 1 if folder else 0)
        while skip < len(page.entries):
            entry = page.entries[skip]
            path = _entry_path(entry)
            if entry.get("type") == "commit_directory":
                # The list ends at its last level: folders there are opened later.
                if path.count("/") + 1 >= limit_level and _is_open(path):
                    folders.append(path)
            elif _may_hold_text(entry) and is_wanted(path, include_source_code=include_source_code):
                if len(found) >= limit or client.calls >= MAX_CALLS_BEFORE_FILE:
                    break
                change = await _read_listed(client, key, commit, path)
                if change.text is not None or change.refused:
                    found.append(change)
            skip += 1
        else:
            next_url, skip = page.next_url, 0
            if next_url is None:
                folders.pop(0)
        if len(folders) > MAX_WAITING_FOLDERS:
            raise ConnectorContentError("Bitbucket repository has too many folders to list")
    if not folders:
        return found, None
    return found, {"folders": folders, "depth": depth, "next": next_url, "skip": skip}


def _is_open(folder: str) -> bool:
    return is_plain_path(folder) and not _THIRD_PARTY.intersection(folder.lower().split("/"))


def _changed_paths(entries: list[dict[str, Any]], *, include_source_code: bool) -> list[str]:
    paths: dict[str, None] = {}
    for entry in entries:
        sides = [entry[side] for side in ("old", "new") if entry.get(side)]
        if not sides:
            raise ConnectorContentError("Bitbucket sent a change without its file")
        for side in sides:
            path = _entry_path(as_object(side))
            if is_wanted(path, include_source_code=include_source_code):
                paths[path] = None
    return list(paths)


async def changed_files(
    client: BitbucketClient,
    key: str,
    at: Position,
    *,
    before: str,
    after: str,
    limit: int,
    include_source_code: bool,
) -> tuple[list[FileChange], Position | None]:
    """The next changed files as they are in ``after``, and the position after them."""
    try:
        # Without ``topic`` Bitbucket may compare with the common ancestor, which after a force
        # push hides what the old commit had.
        page = await client.get_page(
            repository_path(key, "diffstat", f"{after}..{before}"),
            {"topic": "false", "pagelen": _DIFF_PAGE_SIZE},
            next_url=at.get("next"),
        )
    except (BitbucketNotFoundError, BitbucketTimeoutError):
        raise CommitLostError from None
    paths = _changed_paths(page.entries, include_source_code=include_source_code)
    skip: int = at.get("skip", 0)
    found: list[FileChange] = []
    missing = False
    while skip < len(paths) and len(found) < limit and client.calls < MAX_CALLS_BEFORE_FILE:
        change = FileChange(paths[skip], None)
        try:
            entry = await client.get_object(
                source_path(key, after, change.path), {"format": "meta"}
            )
        except BitbucketNotFoundError:
            missing = True
        else:
            if _may_hold_text(entry):
                change = await _read_listed(client, key, after, change.path)
        found.append(change)
        skip += 1
    if missing:
        # A missing file is a deletion only while the commit itself can be read.
        await client.get_object(repository_path(key, "commit", after))
    if skip < len(paths):
        return found, {"next": at.get("next"), "skip": skip}
    if page.next_url is not None:
        return found, {"next": page.next_url, "skip": 0}
    return found, None
