"""Pages without items: the engine ends a run after many of them in a row (``PagingWatch``).

A source with many quiet projects, or a long list of things that are not synced, must stay far
below that limit, or its runs fail for good.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from app.core.config import settings
from app.domains.connectors.services.sync.paging import PagingWatch
from tests import connector_github_support as github_support
from tests import test_connector_gitlab_support as gitlab_support
from tests.connector_github_support import FakeGitHub, FakeRepo
from tests.test_connector_gitlab_support import FakeGitLab, FakeProject


@pytest.fixture(autouse=True)
def _a_tenth(monkeypatch: pytest.MonkeyPatch) -> None:
    """The limit, and with it the sources below, at a tenth of the real size."""
    limit = settings.connector_sync_max_idle_pages // 10
    monkeypatch.setattr(settings, "connector_sync_max_idle_pages", limit)


async def _run(call: Callable[..., Any], cursor: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Every page as the engine reads it: the most pages without items in a row, and the end."""
    watch, most = PagingWatch(), 0
    while True:
        page = await call(cursor=cursor, page_size=100)
        assert not getattr(page, "full_pass_needed", False)
        if not page.has_more:
            return most, page.next_cursor or cursor
        watch = watch.after_page(
            fetched=cursor, following=page.next_cursor, brought_news=bool(page.items)
        )
        most = max(most, watch.idle_pages)
        cursor = page.next_cursor


async def test_many_quiet_gitlab_projects() -> None:
    projects = [FakeProject(number, f"acme/p{number}") for number in range(1, 51)]
    for project in projects:
        project.commit({"README.md": "Hello"})
    credential = gitlab_support.credential(*(str(project.id) for project in projects))
    adapter, context = FakeGitLab(*projects).adapter(), gitlab_support.context(credential)
    _, cursor = await _run(lambda **page: adapter.list_items(**context, **page), {})
    idle, cursor = await _run(lambda **page: adapter.delta_sync(**context, **page), cursor)
    assert idle < 60 and "run" not in cursor


async def test_a_github_repository_full_of_pull_requests_that_are_not_wanted() -> None:
    repository = FakeRepo("acme/docs", 7)
    # 30 on a page.
    for number in range(1, 30 * 110):
        repository.issue(number, pull=True)
        repository.issues[number]["updated_at"] = _second(number)
    credential = github_support.credential("acme/docs", include_pull_requests=False)
    adapter = FakeGitHub(repository).adapter()
    context = github_support._context(credential, None)
    idle, _ = await _run(lambda **page: adapter.list_items(**context, **page), {})
    assert idle < 60


def _second(number: int) -> str:
    minutes, seconds = divmod(number, 60)
    hours, minutes = divmod(minutes, 60)
    return f"2026-06-01T{hours:02}:{minutes:02}:{seconds:02}Z"
