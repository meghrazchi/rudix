"""Files of repositories and wikis: which are synced, and what changed between two commits.

Every wiki is a Git repository (Microsoft documents its file layout), so pages and files are read
the same way: the file lists of the last synced commit and of the current one are compared. This
gives every addition, change, and deletion, however many commits lie between them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from app.domains.connectors.providers.azure_devops.client import (
    AzureDevOpsClient,
    AzureNotFoundError,
    as_object,
)
from app.domains.connectors.providers.azure_devops.config import ProjectRef, guid
from app.domains.connectors.providers.azure_devops.normalizer import (
    GitSource,
    is_below,
    parse_time,
)
from app.domains.connectors.services.provider_adapter import ConnectorContentError

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_PATH_CHARS = 700
MAX_QUOTED_PATH = 1500  # the item's address must fit in 2048 characters
_TEXT = frozenset({"md", "markdown", "mdx", "txt", "text", "rst", "adoc", "asciidoc"})
_TEXT_NAMES = frozenset({"readme", "changelog", "contributing"})
_THIRD_PARTY = frozenset(
    {"node_modules", "bower_components", "vendor", "third_party", "site-packages", ".venv"}
)
_LFS_POINTER = b"version https://git-lfs.github.com/spec/"
_NO_COMMIT = "GitUnresolvableToCommitException"
_NO_ITEM = "GitItemNotFoundException"


class CommitGoneError(Exception):
    """The commit synced last does not exist any more; what was deleted since is not known."""


@dataclass(frozen=True)
class Commit:
    sha: str
    date: str


def _name(row: dict[str, Any]) -> tuple[str, str]:
    source_id, name = guid(row.get("id")), str(row.get("name") or "").strip()
    if source_id is None or not name:
        raise ConnectorContentError("Azure DevOps sent a repository or wiki without its fields")
    return source_id, name


async def read_repositories(client: AzureDevOpsClient, project: ProjectRef) -> list[GitSource]:
    """Repositories the signed-in person may read; disabled ones cannot be read by anyone."""
    rows = await client.get_rows(
        project.organization, project.project_id, "_apis", "git", "repositories"
    )
    found = []
    for row in rows:
        if row.get("isDisabled") is True:
            continue
        source_id, name = _name(row)
        # A repository without a commit has no default branch.
        branch = str(row.get("defaultBranch") or "").removeprefix("refs/heads/") or None
        found.append(GitSource("repo", source_id, name, source_id, branch))
    return found


async def read_wikis(client: AzureDevOpsClient, project: ProjectRef) -> list[GitSource]:
    rows = await client.get_rows(project.organization, project.project_id, "_apis", "wiki", "wikis")
    return [wiki_source(row) for row in rows if row.get("isDisabled") is not True]


def wiki_source(row: dict[str, Any]) -> GitSource:
    """A wiki; of one with several published versions the first is read."""
    source_id, name = _name(row)
    versions = row.get("versions")
    first = versions[0] if isinstance(versions, list) and versions else None
    branch = str(first.get("version") or "") if isinstance(first, dict) else ""
    root = "/" + str(row.get("mappedPath") or "").strip("/")
    repository_id = guid(row.get("repositoryId")) or source_id
    return GitSource("wiki", source_id, name, repository_id, branch or None, root)


def without_wiki_folders(repositories: list[GitSource], wikis: list[GitSource]) -> list[GitSource]:
    """A page of a published code wiki is the same file as in its repository: read it once."""
    found = []
    for repository in repositories:
        shown = {
            wiki.root
            for wiki in wikis
            if (wiki.repository_id, wiki.branch) == (repository.repository_id, repository.branch)
        }
        found.append(
            GitSource(
                repository.kind,
                repository.id,
                repository.name,
                repository.repository_id,
                repository.branch,
                repository.root,
                tuple(sorted(shown)),
            )
        )
    return found


def _segments(project: ProjectRef, source: GitSource, *more: str) -> tuple[str, ...]:
    return (project.project_id, "_apis", "git", "repositories", source.repository_id, *more)


async def head_commit(
    client: AzureDevOpsClient, project: ProjectRef, source: GitSource
) -> Commit | None:
    """The newest commit of the branch; None when there is none yet."""
    if source.branch is None:
        return None
    try:
        rows = await client.get_rows(
            project.organization,
            *_segments(project, source, "commits"),
            params={
                "searchCriteria.itemVersion.version": source.branch,
                "searchCriteria.itemVersion.versionType": "branch",
                "searchCriteria.$top": 1,
            },
        )
    except AzureNotFoundError as exc:
        if exc.kind == _NO_COMMIT:
            return None
        raise
    if not rows:
        return None
    sha, date = rows[0].get("commitId"), as_object(rows[0].get("committer")).get("date")
    if not sha or not date:
        raise ConnectorContentError("Azure DevOps sent a commit without its fields")
    parse_time(date)
    return Commit(str(sha), str(date))


def is_wanted(source: GitSource, path: str) -> bool:
    *folders, name = path.lower().strip("/").split("/")
    if len(path) > MAX_PATH_CHARS or len(quote(path, safe="")) > MAX_QUOTED_PATH:
        return False
    if source.kind == "wiki":
        # Folders with a dot hold attachments and templates.
        hidden = any(folder.startswith(".") for folder in folders)
        return name.endswith(".md") and not hidden and is_below(path, source.root)
    if _THIRD_PARTY.intersection(folders):
        return False
    if name.endswith(".md") and any(is_below(path, folder) for folder in source.skipped):
        return False
    _, dot, suffix = name.rpartition(".")
    return suffix in _TEXT if dot else name in _TEXT_NAMES


async def list_files(
    client: AzureDevOpsClient, project: ProjectRef, source: GitSource, commit: str
) -> dict[str, str]:
    """Path to blob of every wanted file at a commit; the answer has no pages."""
    try:
        rows = await client.get_rows(
            project.organization,
            *_segments(project, source, "items"),
            params={
                "scopePath": source.root,
                "recursionLevel": "full",
                "versionDescriptor.version": commit,
                "versionDescriptor.versionType": "commit",
            },
        )
    except AzureNotFoundError as exc:
        if exc.kind == _NO_ITEM:  # the folder of the wiki does not exist at this commit
            return {}
        if exc.kind == _NO_COMMIT:
            raise CommitGoneError from None
        raise
    files: dict[str, str] = {}
    for row in rows:
        path, blob = row.get("path"), row.get("objectId")
        if not isinstance(path, str) or not isinstance(blob, str):
            raise ConnectorContentError("Azure DevOps sent a file without its fields")
        is_file = row.get("gitObjectType") == "blob" and row.get("isSymLink") is not True
        if is_file and is_wanted(source, path):
            files[path] = blob
    return files


async def download_file(
    client: AzureDevOpsClient, project: ProjectRef, source: GitSource, path: str
) -> bytes:
    if source.branch is None:
        raise ConnectorContentError("Azure DevOps repository has no files")
    content = await client.get_file(
        project,
        *_segments(project, source, "items")[1:],
        params={
            "path": path,
            "versionDescriptor.version": source.branch,
            "versionDescriptor.versionType": "branch",
        },
        max_bytes=MAX_FILE_BYTES,
    )
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        raise ConnectorContentError("Azure DevOps file is not UTF-8 text") from None
    if not content.strip() or b"\x00" in content or content.startswith(_LFS_POINTER):
        raise ConnectorContentError("Azure DevOps file holds no text")
    return content


async def find_source(
    client: AzureDevOpsClient, project: ProjectRef, kind: str, source_id: str
) -> GitSource:
    """One repository or wiki by its id, for a download."""
    if kind == "wiki":
        row = await client.get(
            project.organization, project.project_id, "_apis", "wiki", "wikis", source_id
        )
        return wiki_source(as_object(row))
    row = as_object(
        await client.get(
            project.organization, project.project_id, "_apis", "git", "repositories", source_id
        )
    )
    branch = str(row.get("defaultBranch") or "").removeprefix("refs/heads/") or None
    return GitSource("repo", source_id, "", source_id, branch)
