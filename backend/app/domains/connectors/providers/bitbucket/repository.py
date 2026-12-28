"""A repository as a run sees it: names, main branch, newest commit, and who may read it."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

from app.domains.connectors.providers.bitbucket.access import access_mode
from app.domains.connectors.providers.bitbucket.client import (
    BitbucketClient,
    as_object,
    readers_path,
    repository_path,
)
from app.domains.connectors.providers.bitbucket.settings import plain_uuid
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

_FULL_NAME = re.compile(r"[A-Za-z0-9_.{}-]+/[A-Za-z0-9_.-]+")
_SHA = re.compile(r"[0-9a-f]{40,64}")


@dataclass(frozen=True)
class Repository:
    key: str
    full_name: str
    # None: the repository has no commit yet.
    branch: str | None
    mode: str

    @classmethod
    def from_api(cls, key: str, data: Mapping[str, Any], *, readers_readable: bool) -> Repository:
        full_name = data.get("full_name")
        if (
            plain_uuid(data.get("uuid")) != key.partition("/")[2]
            or not isinstance(full_name, str)
            or not _FULL_NAME.fullmatch(full_name)
        ):
            raise ConnectorContentError("Bitbucket sent a repository without its fields")
        main = data.get("mainbranch")
        branch = as_object(main).get("name") if main else None
        return cls(
            key,
            full_name,
            str(branch) if branch else None,
            access_mode(data, readers_readable=readers_readable),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def name(self) -> str:
        return self.full_name.rpartition("/")[2]


@dataclass(frozen=True)
class Commit:
    sha: str
    date: str


async def read_repository(client: BitbucketClient, key: str) -> Repository:
    """The repository as it is while an item is read. It is not asked whether the readers can be
    listed: when they cannot, the listing already said ``unknown``."""
    data = await client.get_object(repository_path(key))
    return Repository.from_api(key, data, readers_readable=True)


async def read_repository_access(client: BitbucketClient, key: str) -> Repository:
    """The repository with its mode: public, people we can list, or unknown."""
    data = await client.get_object(repository_path(key))
    readable = True
    if data.get("is_private") is not False:
        try:
            await client.get_page(readers_path(key), {"pagelen": 10})
        except ConnectorPermissionError:  # the signed-in person is no admin here
            readable = False
    return Repository.from_api(key, data, readers_readable=readable)


async def head_commit(client: BitbucketClient, repository: Repository) -> Commit | None:
    """The newest commit of the main branch; None when there is none.

    The branch is looked up with a filter, because a name may hold slashes.
    """
    if repository.branch is None:
        return None
    if '"' in repository.branch:
        raise ConnectorContentError("Bitbucket main branch has a name that cannot be looked up")
    page = await client.get_page(
        repository_path(repository.key, "refs", "branches"),
        {"q": f'name = "{repository.branch}"', "pagelen": 10},
    )
    for entry in page.entries:
        if entry.get("name") == repository.branch:
            target = as_object(entry.get("target"))
            sha, date = str(target.get("hash")), target.get("date")
            if not _SHA.fullmatch(sha) or not date:
                raise ConnectorContentError("Bitbucket sent a branch without its commit")
            return Commit(sha, str(date))
    return None
