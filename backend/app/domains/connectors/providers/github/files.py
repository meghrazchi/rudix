"""Files of a repository: which are synced, and what changed between two commits.

The trees of the last synced commit and of the current one are compared. This gives every
addition, change, and deletion (a rename is one of each) whatever their number and also after
a force push, where GitHub's compare call stops at 300 files or compares with another commit.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from app.domains.connectors.providers.github.client import (
    GitHubClient,
    GitHubNotFoundError,
    GitHubStatusError,
    as_object,
    repository_path,
)
from app.domains.connectors.providers.github.normalizer import Repository
from app.domains.connectors.services.provider_adapter import ConnectorContentError

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_PATH_CHARS = 800
MAX_QUOTED_PATH = 1100  # the item's address must fit in 2048 characters
MAX_TREE_REQUESTS = 300
_FILE_MODES = frozenset({"100644", "100755"})  # no symbolic links, no submodules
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


@dataclass(frozen=True)
class Commit:
    sha: str
    tree: str
    date: str


@dataclass(frozen=True)
class FileChange:
    path: str
    blob: str | None  # None: the file is gone


def is_wanted(path: str, *, include_source_code: bool) -> bool:
    *folders, name = path.lower().split("/")
    if len(path) > MAX_PATH_CHARS or len(quote(path)) > MAX_QUOTED_PATH:
        return False
    if _THIRD_PARTY.intersection(folders):
        return False
    stem, dot, suffix = name.rpartition(".")
    if not dot:
        return name in _TEXT_NAMES
    if suffix in _TEXT:
        return True
    return include_source_code and suffix in _SOURCE and not stem.endswith(".min")


async def _commit(client: GitHubClient, repository: Repository, sha: str) -> Commit:
    path = repository_path(repository.full_name, "git", "commits", sha)
    data = await client.get_object(path)
    tree = as_object(data.get("tree")).get("sha")
    date = as_object(data.get("committer")).get("date")
    if not tree or not date:
        raise ConnectorContentError("GitHub sent a commit without its fields")
    return Commit(sha, str(tree), str(date))


async def head_commit(client: GitHubClient, repository: Repository) -> Commit | None:
    """The newest commit of the default branch; None for a repository without commits."""
    path = repository_path(
        repository.full_name, "git", "ref", "heads", *repository.branch.split("/")
    )
    try:
        reference = await client.get_object(path)
    except GitHubStatusError as exc:
        if exc.status == 409:  # "Git Repository is empty"
            return None
        raise
    sha = as_object(reference.get("object")).get("sha")
    if not sha:
        raise ConnectorContentError("GitHub sent a branch without a commit")
    return await _commit(client, repository, str(sha))


async def earlier_commit(client: GitHubClient, repository: Repository, sha: str) -> Commit | None:
    """The commit synced last; None when GitHub has removed it."""
    try:
        return await _commit(client, repository, sha)
    except GitHubNotFoundError:
        return None
    except GitHubStatusError as exc:
        if exc.status == 422:
            return None
        raise


async def _tree(
    client: GitHubClient, repository: Repository, sha: str, *, recursive: bool
) -> tuple[list[dict[str, Any]], bool]:
    path = repository_path(repository.full_name, "git", "trees", sha)
    data = await client.get_object(path, {"recursive": 1} if recursive else None)
    entries = data.get("tree")
    if not isinstance(entries, list) or not isinstance(data.get("truncated"), bool):
        raise ConnectorContentError("GitHub sent a tree without its fields")
    return [as_object(entry) for entry in entries], data["truncated"]


async def _files(
    client: GitHubClient, repository: Repository, tree: str | None, *, include_source_code: bool
) -> dict[str, str]:
    """Path to blob of every wanted file; a tree above GitHub's limit is read in parts."""
    files: dict[str, str] = {}
    pending = deque([("", tree)] if tree else [])
    requests = 0
    while pending:
        prefix, sha = pending.popleft()
        entries, truncated = await _tree(client, repository, sha, recursive=True)
        requests += 1
        if truncated:
            entries, truncated = await _tree(client, repository, sha, recursive=False)
            requests += 1
            if not truncated:
                pending.extend(
                    (f"{prefix}{entry.get('path')}/", str(entry.get("sha")))
                    for entry in entries
                    if entry.get("type") == "tree"
                )
        if truncated or requests + len(pending) > MAX_TREE_REQUESTS:
            raise ConnectorContentError("GitHub repository has too many files to list")
        for entry in entries:
            path = f"{prefix}{entry.get('path')}"
            size = entry.get("size")
            if (
                entry.get("mode") in _FILE_MODES
                and isinstance(size, int)
                and 0 < size <= MAX_FILE_BYTES
                and is_wanted(path, include_source_code=include_source_code)
            ):
                files[path] = str(entry.get("sha"))
    return files


async def file_changes(
    client: GitHubClient,
    repository: Repository,
    *,
    before: str | None,
    after: str | None,
    everything: bool,
    include_source_code: bool,
) -> list[FileChange]:
    """Changes between two trees by path; ``everything`` also returns unchanged files."""
    if before == after and not everything:
        return []
    new = await _files(client, repository, after, include_source_code=include_source_code)
    if before == after:
        old = new
    else:
        old = await _files(client, repository, before, include_source_code=include_source_code)
    return [
        FileChange(path, new.get(path))
        for path in sorted(old.keys() | new.keys())
        if everything or old.get(path) != new.get(path)
    ]


async def download_file(client: GitHubClient, full_name: str, path: str) -> bytes:
    content = await client.get_raw(
        repository_path(full_name, "contents", *path.split("/")), max_bytes=MAX_FILE_BYTES
    )
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        raise ConnectorContentError("GitHub file is not UTF-8 text") from None
    if b"\x00" in content or content.startswith(_LFS_POINTER):
        raise ConnectorContentError("GitHub file holds no text")
    return content
