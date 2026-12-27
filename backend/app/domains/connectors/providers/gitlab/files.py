"""Files of a project: which are synced, and what changed between two commits.

A full pass reads the recursive tree page by page. A delta compares the folders of the last synced
commit and of the current one and opens only folders whose id differs. This finds every
addition, change, and deletion (a rename is one of each), also after a force push, and costs as
many calls as folders changed. GitLab's compare call is not used: its diffs have a limit.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.gitlab.client import (
    GitLabClient,
    GitLabNotFoundError,
    Params,
    as_object,
    is_plain_path,
    project_path,
)
from app.domains.connectors.providers.gitlab.normalizer import is_short_enough
from app.domains.connectors.providers.gitlab.project import Project
from app.domains.connectors.services.provider_adapter import ConnectorContentError

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_CALLS_PER_PAGE = 20
MAX_FOLDER_PAGES = 50
MAX_WAITING_FOLDERS = 2000
_FILE_MODES = frozenset({"100644", "100755"})  # no symbolic links, no submodules
# The id of a file without content is always the same (SHA-1, SHA-256 repositories).
_EMPTY_FILES = frozenset(
    {
        "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
        "473a0f4c3be8a93681a267e3b1e9a7dcda1185436fe141f7749120a303721813",
    }
)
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


class TreeLostError(Exception):
    """The earlier tree cannot be compared any more; all files have to be read again."""


@dataclass(frozen=True)
class Commit:
    sha: str
    date: str


@dataclass(frozen=True)
class FileChange:
    path: str
    blob: str | None  # None: the file is gone


# A folder to compare: its path, and whether the earlier and the current tree have it.
Folder = tuple[str, bool, bool]
ROOT: Folder = ("", True, True)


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


async def head_commit(client: GitLabClient, project: Project) -> Commit | None:
    """The newest commit of the default branch; None for a project without commits."""
    if project.branch is None:
        return None
    path = project_path(project.id, "repository", "branches", project.branch)
    commit = as_object((await client.get_object(path)).get("commit"))
    if not commit.get("id") or not commit.get("committed_date"):
        raise ConnectorContentError("GitLab sent a branch without its commit")
    return Commit(str(commit["id"]), str(commit["committed_date"]))


async def tree_page(
    client: GitLabClient, project: Project, params: Params, token: str | None
) -> tuple[list[dict[str, Any]], str | None]:
    """Entries of a tree and the position of the next page."""
    position: Params = {"page_token": token} if token else {}
    page = await client.get_page(
        project_path(project.id, "repository", "tree"),
        {"pagination": "keyset", **params, **position},
    )
    following = page.next_value("page_token")
    if following is not None and following == token:
        raise ConnectorContentError("GitLab repeats the file list; the sync was stopped")
    if not all(entry.get("path") and entry.get("id") for entry in page.entries):
        raise ConnectorContentError("GitLab sent a file list without its fields")
    return page.entries, following


def wanted_blob(entry: dict[str, Any] | None, *, include_source_code: bool) -> str | None:
    """The id of the content when the entry is a file to sync."""
    if (
        entry is None
        or entry.get("type") != "blob"
        or entry.get("mode") not in _FILE_MODES
        or entry["id"] in _EMPTY_FILES
        or not is_wanted(str(entry["path"]), include_source_code=include_source_code)
    ):
        return None
    return str(entry["id"])


async def all_files(
    client: GitLabClient,
    project: Project,
    commit: str,
    token: str | None,
    *,
    page_size: int,
    include_source_code: bool,
) -> tuple[list[FileChange], str | None]:
    """The next files of a commit and the position after them; None at the end."""
    params: Params = {"recursive": "true", "ref": commit, "per_page": page_size}
    for _ in range(MAX_CALLS_PER_PAGE):
        entries, token = await tree_page(client, project, params, token)
        found = [
            FileChange(str(entry["path"]), blob)
            for entry in entries
            if (blob := wanted_blob(entry, include_source_code=include_source_code))
        ]
        if found or token is None:
            break
    return found, token


async def _folder(
    client: GitLabClient, project: Project, commit: str, path: str
) -> dict[str, dict[str, Any]]:
    params: Params = {"ref": commit, "per_page": 100, **({"path": path} if path else {})}
    found: dict[str, dict[str, Any]] = {}
    token = None
    for _ in range(MAX_FOLDER_PAGES):
        entries, token = await tree_page(client, project, params, token)
        found.update({str(entry["path"]): entry for entry in entries})
        if token is None:
            return found
    raise TreeLostError


async def changed_files(
    client: GitLabClient,
    project: Project,
    folders: list[Folder],
    *,
    before: str,
    after: str,
    page_size: int,
    include_source_code: bool,
) -> tuple[list[FileChange], list[Folder]]:
    """Changes found in the next folders, and the folders still to compare."""
    waiting = list(folders)
    changes: list[FileChange] = []
    for _ in range(MAX_CALLS_PER_PAGE // 2):
        if not waiting or len(changes) >= page_size:
            break
        path, in_old, in_new = waiting.pop(0)
        try:
            old = await _folder(client, project, before, path) if in_old else {}
        except GitLabNotFoundError:  # the commit was removed after a force push
            raise TreeLostError from None
        new = await _folder(client, project, after, path) if in_new else {}
        for name in sorted(old.keys() | new.keys()):
            was, now = old.get(name), new.get(name)
            if was == now:
                continue
            had_folder = was is not None and was.get("type") == "tree"
            has_folder = now is not None and now.get("type") == "tree"
            if had_folder or has_folder:
                waiting.append((name, had_folder, has_folder))
            old_blob = wanted_blob(was, include_source_code=include_source_code)
            new_blob = wanted_blob(now, include_source_code=include_source_code)
            if old_blob != new_blob:
                changes.append(FileChange(name, new_blob))
    if len(waiting) > MAX_WAITING_FOLDERS:
        raise TreeLostError
    return changes, waiting


async def download_file(client: GitLabClient, project_id: str, path: str) -> bytes:
    """The file as it is now on the default branch."""
    content, _ = await client.get_raw(
        project_path(project_id, "repository", "files", path, "raw"), max_bytes=MAX_FILE_BYTES
    )
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        raise ConnectorContentError("GitLab file is not UTF-8 text") from None
    if b"\x00" in content or content.startswith(_LFS_POINTER):
        raise ConnectorContentError("GitLab file holds no text")
    return content
