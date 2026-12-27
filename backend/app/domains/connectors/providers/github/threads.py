"""Issues and pull requests with their comments, one document each."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.github.client import (
    GitHubClient,
    GitHubNotFoundError,
    GitHubStatusError,
    repository_path,
)
from app.domains.connectors.providers.github.normalizer import (
    Comment,
    IssueDocument,
    Repository,
    comments_from_api,
    is_pull_request,
    issue_document,
    issue_number,
)

# Per kind, 100 entries a page; GitHub returns the oldest first.
MAX_COMMENT_PAGES = 10
_GONE = frozenset({301, 410})  # moved to another repository, deleted


async def get_issue(client: GitHubClient, repository: Repository, number: int) -> dict[str, Any]:
    """Redirects are refused, so an issue moved elsewhere is never read as one of ours."""
    path = repository_path(repository.full_name, "issues", str(number))
    return await client.get_object(path)


async def load_document(
    client: GitHubClient, repository: Repository, issue: Mapping[str, Any]
) -> IssueDocument:
    number = str(issue_number(issue))
    sources: list[tuple[str, str, str]] = []
    if issue.get("comments") != 0:
        sources.append(("comment", "issues", "comments"))
    if is_pull_request(issue):
        sources += [("review", "pulls", "reviews"), ("remark", "pulls", "comments")]
    comments: list[Comment] = []
    cut = False
    for kind, collection, listing in sources:
        path = repository_path(repository.full_name, collection, number, listing)
        entries, was_cut = await client.get_all(path, max_pages=MAX_COMMENT_PAGES)
        comments += comments_from_api(kind, entries)
        cut = cut or was_cut
    return issue_document(repository, issue, comments, cut=cut)


async def load_listed(
    client: GitHubClient, repository: Repository, issue: Mapping[str, Any]
) -> IssueDocument | None:
    """The document of an issue from a list; None when it was removed in the meantime.

    A failed comment call alone proves nothing, so the issue itself is asked again.
    """
    try:
        return await load_document(client, repository, issue)
    except (GitHubNotFoundError, GitHubStatusError):
        if await _is_gone(client, repository, issue_number(issue)):
            return None
        raise


async def _is_gone(client: GitHubClient, repository: Repository, number: int) -> bool:
    try:
        await get_issue(client, repository, number)
    except GitHubNotFoundError:
        return True
    except GitHubStatusError as exc:
        if exc.status in _GONE:
            return True
        raise
    return False
