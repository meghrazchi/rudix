"""Pull requests with their comments, one document each."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.bitbucket.client import BitbucketClient, repository_path
from app.domains.connectors.providers.bitbucket.normalizer import (
    Document,
    pull_request_document,
    pull_request_number,
)
from app.domains.connectors.providers.bitbucket.repository import Repository

MAX_COMMENT_PAGES = 10  # of 100 entries, oldest first


async def get_pull_request(client: BitbucketClient, key: str, number: int) -> dict[str, Any]:
    return await client.get_object(repository_path(key, "pullrequests", str(number)))


async def load_document(
    client: BitbucketClient, repository: Repository, pull_request: Mapping[str, Any]
) -> Document:
    comments: list[dict[str, Any]] = []
    cut = False
    if pull_request.get("comment_count") != 0:
        number = str(pull_request_number(pull_request))
        comments, cut = await client.get_all(
            repository_path(repository.key, "pullrequests", number, "comments"),
            max_pages=MAX_COMMENT_PAGES,
        )
    return pull_request_document(repository, pull_request, comments, cut=cut)
