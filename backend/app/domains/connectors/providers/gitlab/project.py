"""A project as a run sees it: names, branch, and the access mode of each kind of content."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from app.domains.connectors.providers.gitlab.access import access_modes
from app.domains.connectors.providers.gitlab.client import HOST, GitLabClient, project_path
from app.domains.connectors.providers.gitlab.settings import KINDS
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

_PATH = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+")


@dataclass(frozen=True)
class Project:
    id: str
    path: str
    created_at: str
    # None: the repository has no commit.
    branch: str | None
    modes: dict[str, str] = field(default_factory=dict)
    members_readable: bool = False

    @classmethod
    def from_api(cls, key: str, data: Mapping[str, Any]) -> Project:
        path, created_at = data.get("path_with_namespace"), data.get("created_at")
        if (
            str(data.get("id")) != key
            or not isinstance(path, str)
            or not _PATH.fullmatch(path)
            or not created_at
        ):
            raise ConnectorContentError("GitLab sent a project without its fields")
        branch = None if data.get("empty_repo") is True else data.get("default_branch")
        return cls(key, path, str(created_at), str(branch) if branch else None)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def url(self) -> str:
        return f"https://{HOST}/{self.path}"

    @property
    def name(self) -> str:
        return self.path.rpartition("/")[2]


async def read_project(client: GitLabClient, key: str) -> Project:
    """The project as it is while an item is read. It is not asked whether the members can be
    listed: when they cannot, the listing already said ``unknown``."""
    data = await client.get_object(project_path(key))
    modes = access_modes(data, KINDS, members_readable=True)
    return replace(Project.from_api(key, data), modes=modes, members_readable=True)


async def read_project_access(client: GitLabClient, key: str, kinds: Iterable[str]) -> Project:
    """The project with its modes: public, members we can list, unknown, or switched off."""
    data = await client.get_object(project_path(key))
    project = Project.from_api(key, data)
    try:
        await client.get_page(project_path(key, "members", "all"), {"per_page": 1})
        readable = True
    except ConnectorPermissionError:  # also 404
        readable = False
    modes = access_modes(data, kinds, members_readable=readable)
    return Project(project.id, project.path, project.created_at, project.branch, modes, readable)
