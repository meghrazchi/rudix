"""GitLab connector: full pass, delta, deletions, cursors, and lists that misbehave."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.gitlab import files, walker
from app.domains.connectors.providers.gitlab.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.gitlab.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)
from tests.test_connector_gitlab_support import (
    API,
    CONNECTION,
    NOW,
    ORG,
    START,
    FakeGitLab,
    FakeProject,
    context,
    credential,
    delta,
    entry,
    full,
    later,
    needs_full_pass,
    note,
)

CRED = credential()
ONLY_FILES = {"include_issues": False, "include_merge_requests": False, "include_wiki": False}


def filled() -> FakeProject:
    project = FakeProject()
    project.commit({"README.md": "Hello", "docs/setup.md": "Setup", "src/deep/app.py": "x"})
    project.thread(1, updated_at="2026-07-01T00:00:00.000Z")
    project.thread(2, confidential=True)
    project.thread(3, updated_at="2025-01-01T00:00:00.000Z")
    project.merge_request(1)
    project.merge_request(2)
    project.page("home", "Start")
    project.page("team/rules", "Be kind")
    return project


EVERYTHING = {
    "file:7:README.md",
    "file:7:docs/setup.md",
    "issue:7#1",
    "issue:7#2",
    "merge_request:7!1",
    "merge_request:7!2",
    "wiki:7:home",
    "wiki:7:team/rules",
}


async def test_contract_and_registration() -> None:
    adapter = FakeGitLab(filled()).adapter()
    await run_adapter_contract_suite(
        adapter, organization_id=ORG, connection_id=CONNECTION, credential=CRED
    )
    assert PROVIDER_KEY == REGISTRATION.key == "gitlab"
    assert REGISTRATION.oauth is not None
    assert REGISTRATION.oauth.default_scopes == ("read_api",)
    # No customer can point the sign-in, with the operator's secret, at another host.
    assert REGISTRATION.oauth.endpoint_params == {}
    assert ADAPTER._now().tzinfo is not None


@pytest.mark.parametrize("page_size", [1, 2, 100])
async def test_full_pass_then_repeat_and_quiet_delta(page_size: int) -> None:
    gitlab = FakeGitLab(filled())
    items, cursor = await full(gitlab, CRED, page_size=page_size)
    assert set(items) == EVERYTHING
    again, _ = await full(gitlab, CRED, page_size=7)
    hashes = {key: item.content_hash for key, item in items.items()}
    assert {key: item.content_hash for key, item in again.items()} == hashes
    gitlab.now = NOW + timedelta(hours=1)
    changes, cursor = await delta(gitlab, CRED, cursor, page_size=page_size)
    # The wiki has no times, so its pages are listed every time, with the same hash.
    assert {key: item.content_hash for key, item in changes.items()} == {
        key: hashes[key] for key in EVERYTHING if key.startswith("wiki:")
    }
    assert "run" not in cursor


@pytest.mark.parametrize("page_size", [1, 100])
async def test_delta_reports_edits_renames_and_deletions(page_size: int) -> None:
    project = filled()
    gitlab = FakeGitLab(project)
    before, cursor = await full(gitlab, CRED)
    project.commit({"README.md": "Changed", "guide/a/b.md": "Setup", "src/deep/app.py": "y"})
    project.thread(1, updated_at=later(1), state="closed")
    project.merge_request(3, updated_at=later(1))
    del project.wiki["home"]
    project.page("team/rules", "Be very kind")
    gitlab.now = NOW + timedelta(hours=2)
    changes, cursor = await delta(gitlab, CRED, cursor, page_size=page_size)
    assert set(changes) == {
        "file:7:README.md",
        "file:7:docs/setup.md",
        "file:7:guide/a/b.md",
        "issue:7#1",
        "merge_request:7!3",
        "wiki:7:home",
        "wiki:7:team/rules",
    }
    assert {key for key, item in changes.items() if item is None} == {
        "file:7:docs/setup.md",
        "wiki:7:home",
    }
    # A moved file keeps its text, so the hash is the same.
    moved = changes["file:7:guide/a/b.md"]
    assert moved.content_hash == before["file:7:docs/setup.md"].content_hash
    assert moved.provider_parent_id == "folder:7:guide/a"
    for key in ("issue:7#1", "wiki:7:team/rules"):
        assert changes[key].content_hash != before[key].content_hash
    gitlab.now = NOW + timedelta(hours=3)
    assert set((await delta(gitlab, CRED, cursor))[0]) == {"wiki:7:team/rules"}


async def test_only_changed_folders_are_opened() -> None:
    project = filled()
    gitlab = FakeGitLab(project)
    cred = credential(**ONLY_FILES)
    _, cursor = await full(gitlab, cred)
    project.commit({**project.commits[project.head], "docs/setup.md": "New"})
    gitlab.requests.clear()
    assert set((await delta(gitlab, cred, cursor))[0]) == {"file:7:docs/setup.md"}
    opened = [r.url.params.get("path") for r in gitlab.requests if "/tree" in r.url.path]
    assert opened == [None, None, "docs", "docs"]


async def test_a_change_deep_in_a_large_folder_is_found() -> None:
    project = FakeProject()
    many = {f"docs/a{number:03}.md": "x" for number in range(150)}
    project.commit(many)
    gitlab = FakeGitLab(project)
    items, cursor = await full(gitlab, CRED)
    assert len(items) == 150
    project.commit({**many, "docs/a149.md": "y"})
    assert set((await delta(gitlab, CRED, cursor))[0]) == {"file:7:docs/a149.md"}


async def test_a_file_that_becomes_a_folder_and_back() -> None:
    project = FakeProject()
    project.commit({"notes.md": "a file"})
    gitlab = FakeGitLab(project)
    _, cursor = await full(gitlab, CRED)
    project.commit({"notes.md/inner.md": "text"})
    changes, cursor = await delta(gitlab, CRED, cursor)
    assert changes["file:7:notes.md"] is None and changes["file:7:notes.md/inner.md"]
    project.commit({"notes.md": "a file"})
    changes, _ = await delta(gitlab, CRED, cursor)
    assert changes["file:7:notes.md/inner.md"] is None and changes["file:7:notes.md"]


async def test_a_lost_commit_or_too_many_changes_need_a_full_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = filled()
    gitlab = FakeGitLab(project)
    _, cursor = await full(gitlab, CRED)
    old = project.head
    project.commit({"docs/setup.md": "New", "other/a.md": "New"})
    with monkeypatch.context() as patch:
        patch.setattr(files, "MAX_WAITING_FOLDERS", 1)
        patch.setattr(files, "MAX_CALLS_PER_PAGE", 2)
        assert await needs_full_pass(gitlab, CRED, cursor)
        patch.setattr(files, "MAX_FOLDER_PAGES", 0)
        assert await needs_full_pass(gitlab, CRED, cursor)
    del project.commits[old]  # after a force push
    assert await needs_full_pass(gitlab, CRED, cursor)
    project.fields["empty_repo"] = True
    assert await needs_full_pass(gitlab, CRED, cursor)


async def test_an_empty_project_gets_its_first_files() -> None:
    project = FakeProject()
    gitlab = FakeGitLab(project)
    items, cursor = await full(gitlab, CRED)
    assert items == {}
    project.commit({"README.md": "Hello"})
    changes, _ = await delta(gitlab, CRED, cursor)
    assert list(changes) == ["file:7:README.md"]


async def test_changed_access_sends_every_item_again() -> None:
    project = filled()
    project.fields["visibility"] = "public"
    gitlab = FakeGitLab(project)
    items, cursor = await full(gitlab, CRED)
    open_items = {k for k, i in items.items() if i.access.mode is ItemAccessMode.public_in_source}
    assert open_items == EVERYTHING - {"issue:7#2"}
    project.fields["visibility"] = "private"
    project.commit({"README.md": "Hello"})
    # Much later: issues that left the history window must lose public access too.
    gitlab.now = NOW + timedelta(days=300)
    changes, cursor = await delta(gitlab, CRED, cursor)
    assert set(changes) == EVERYTHING and changes.pop("file:7:docs/setup.md") is None
    assert {i.access.mode for i in changes.values()} == {ItemAccessMode.restricted}
    project.people = None
    changes, cursor = await delta(gitlab, CRED, cursor)
    assert set(changes) == EVERYTHING - {"file:7:docs/setup.md"}
    assert {i.access.mode for i in changes.values()} == {ItemAccessMode.unknown}


async def test_an_issue_that_becomes_confidential_is_closed_in_the_next_delta() -> None:
    project = filled()
    gitlab = FakeGitLab(project)
    before, cursor = await full(gitlab, CRED)
    project.thread(1, updated_at=later(1), confidential=True)
    changes, _ = await delta(gitlab, CRED, cursor)
    after = changes["issue:7#1"]
    assert [r.provider_id for r in before["issue:7#1"].access.readers] == ["project:7:10"]
    assert [r.provider_id for r in after.access.readers] == ["project:7:15"]
    assert after.content_hash == before["issue:7#1"].content_hash


async def test_changed_selection_needs_a_full_pass() -> None:
    project = filled()
    gitlab = FakeGitLab(project)
    _, cursor = await full(gitlab, CRED)
    assert await needs_full_pass(gitlab, credential(include_source_code=True), cursor)
    assert await needs_full_pass(gitlab, CRED, {"token": "old shape"})
    project.fields["wiki_access_level"] = "disabled"
    assert await needs_full_pass(gitlab, CRED, cursor)


async def test_settings_changed_during_a_full_pass_stop_it() -> None:
    adapter = FakeGitLab(filled()).adapter()
    page = await adapter.list_items(**context(CRED), cursor={}, page_size=1)
    with pytest.raises(ConnectorContentError, match="settings changed"):
        await adapter.list_items(
            **context(credential(include_wiki=False)),
            cursor=page.next_cursor or {},
            page_size=1,
        )


async def test_selection_options() -> None:
    other = FakeProject(9, "acme/other")
    gitlab = FakeGitLab(filled(), other)
    items, _ = await full(gitlab, credential("7", "9", include_source_code="true", **ONLY_FILES))
    assert set(items) == {"file:7:README.md", "file:7:docs/setup.md", "file:7:src/deep/app.py"}
    items, _ = await full(gitlab, credential(include_files="false", history_months=36))
    assert "issue:7#3" in items and "file:7:README.md" not in items
    # A job for one source reads only that project.
    assert (await full(gitlab, credential("7"), source="9"))[0] == {}
    for name in ("repository", "issues", "merge_requests", "wiki"):
        other.fields[f"{name}_access_level"] = "disabled"
    assert (await full(gitlab, credential("9")))[0] == {}


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({"projects": []}, "No GitLab project"),
        ({"projects": "7"}, "No GitLab project"),
        ({"projects": ["acme/docs"]}, "project ID"),
        ({"projects": [str(n) for n in range(1, 502)]}, "At most"),
        ({"history_months": 0}, "history_months"),
        ({"history_months": "many"}, "history_months"),
        ({"include_issues": "maybe"}, "include_issues"),
        ({"include_files": False, **ONLY_FILES}, "at least one kind"),
    ],
)
async def test_bad_settings_fail_before_any_request(config: dict[str, Any], message: str) -> None:
    gitlab = FakeGitLab()
    with pytest.raises(ConnectorContentError, match=message):
        await full(gitlab, {**CRED, **config})
    assert gitlab.requests == []


async def test_unreadable_project_stops_the_full_pass() -> None:
    with pytest.raises(ConnectorPermissionError):
        await full(FakeGitLab(filled()), credential("7", "8", history_months=""))


async def test_many_merge_requests_of_the_same_moment(monkeypatch: pytest.MonkeyPatch) -> None:
    project = FakeProject()
    for number in range(1, 8):
        project.merge_request(number)
    project.merge_request(8, updated_at="2026-06-02T00:00:00.000Z")
    project.merge_request(9, updated_at="2026-06-03T00:00:00.000Z")
    gitlab = FakeGitLab(project)
    assert len((await full(gitlab, CRED, page_size=2))[0]) == 9
    monkeypatch.setattr(walker, "MAX_SAME_TIME_PAGES", 2)
    with pytest.raises(ConnectorContentError, match="repeats the merge request list"):
        await full(gitlab, CRED, page_size=2)


NEXT = '<https://gitlab.com/x?page=2&cursor=same&page_token=same>; rel="next"'


@pytest.mark.parametrize(
    ("path", "body", "message"),
    [
        ("/repository/tree", [], "repeats the file list"),
        ("/issues", [], "repeats the issue list"),
        (
            "/merge_requests",
            [{"iid": 1, "updated_at": "2020-01-01", "created_at": START, "user_notes_count": 0}],
            "repeats the merge request list",
        ),
        ("/wikis", [], "only a part"),
    ],
)
async def test_lists_that_do_not_end(path: str, body: Any, message: str) -> None:
    gitlab = FakeGitLab(filled())
    gitlab.answer(API + path, 200, body, link=NEXT)
    with pytest.raises(ConnectorContentError, match=message):
        await full(gitlab, CRED)


async def test_an_empty_merge_request_page_with_a_next_one_is_not_the_end() -> None:
    gitlab = FakeGitLab(FakeProject())
    pages: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        pages.append(request.url.params["page"])
        return httpx.Response(200, json=[], headers={"link": NEXT} if len(pages) == 1 else {})

    gitlab.overrides[f"{API}/merge_requests"] = answer
    await full(gitlab, CRED)
    assert pages == ["1", "2"]


@pytest.mark.parametrize(
    ("link", "message"),
    [
        ("<https://evil.example/x?cursor=a>", "unexpected host"),
        ("<http://gitlab.com/x?cursor=a>", "unexpected host"),
        ("<https://gitlab.com/x>", "without its position"),
    ],
)
async def test_hostile_next_link(link: str, message: str) -> None:
    gitlab = FakeGitLab(FakeProject())
    gitlab.answer(f"{API}/issues", 200, [], link=f'{link}; rel="next"')
    with pytest.raises(ConnectorContentError, match=message):
        await full(gitlab, CRED)
    assert {request.url.host for request in gitlab.requests} == {"gitlab.com"}


async def test_issue_removed_during_the_pass() -> None:
    project = filled()
    gitlab = FakeGitLab(project)
    _, cursor = await full(gitlab, CRED)
    project.thread(1, updated_at=later(1), user_notes_count=1)
    gitlab.answer(f"{API}/issues/1/notes", 404)
    # The issue still exists: the failed call must not pass as a deletion.
    with pytest.raises(ConnectorPermissionError):
        await full(gitlab, CRED)
    gitlab.answer(f"{API}/issues/1", 404)
    assert "issue:7#1" not in (await full(gitlab, CRED))[0]
    assert (await delta(gitlab, CRED, cursor))[0]["issue:7#1"] is None


async def test_a_wiki_that_lost_most_pages_needs_a_full_pass() -> None:
    project = FakeProject()
    for number in range(30):
        project.page(f"page-{number}", "text")
    gitlab = FakeGitLab(project)
    _, cursor = await full(gitlab, CRED)
    project.wiki = {}
    assert await needs_full_pass(gitlab, CRED, cursor)


async def test_large_wiki_waits_for_the_full_pass_with_deletions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(walker, "MAX_KNOWN_WIKI_PAGES", 1)
    project = filled()
    gitlab = FakeGitLab(project)
    _, cursor = await full(gitlab, CRED)
    del project.wiki["home"]
    assert "wiki:7:home" not in (await delta(gitlab, CRED, cursor))[0]
    assert "wiki:7:home" not in (await full(gitlab, CRED))[0]


async def test_unwanted_files_and_wiki_pages_are_left_out() -> None:
    project = FakeProject()
    project.commit({"x": ""})
    project.page("a/../b", "odd")
    project.page("x" * 900, "long")
    gitlab = FakeGitLab(project)
    names = ["LICENSE", "Readme", "node_modules/x/readme.md", "app.min.js", "app.js", "photo.png"]
    names += ["a" * 900 + ".md", "\u00e4" * 300 + ".md", "docs/../up.md"]
    odd = [
        entry("link.md", mode="120000"),
        entry("empty.md", id="e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"),
        entry("docs", type="tree"),
    ]
    gitlab.answer(f"{API}/repository/tree", 200, [*map(entry, names), *odd])
    items, _ = await full(gitlab, credential(include_source_code=True))
    assert set(items) == {"file:7:Readme", "file:7:app.js"}


async def test_pages_without_wanted_files_are_skipped_in_one_call() -> None:
    project = FakeProject()
    project.commit({**{f"a{n:02}.png": "x" for n in range(30)}, "z.md": "text"})
    gitlab = FakeGitLab(project)
    page = await gitlab.adapter().list_items(**context(CRED), cursor={}, page_size=2)
    assert [item.provider_item_id for item in page.items] == ["file:7:z.md"]
    page = await gitlab.adapter().list_items(**context(CRED), cursor={}, page_size=1)
    assert page.items == [] and page.has_more


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("", []),
        ("", {"id": 7, "path_with_namespace": "acme/docs"}),
        ("", {"id": 8, "path_with_namespace": "acme/docs", "created_at": START}),
        ("", {"id": 7, "path_with_namespace": "acme/../<x>", "created_at": START}),
        ("/repository/branches/main", {"commit": {}}),
        ("/repository/tree", [{"path": "a.md"}]),
        ("/issues", {"message": "odd"}),
        ("/issues", [{"title": "no number", "user_notes_count": 0}]),
        ("/issues", [{"iid": 1, "user_notes_count": 0, "created_at": "soon"}]),
        ("/wikis", [{"title": "no slug"}]),
    ],
)
async def test_answers_without_needed_fields_are_errors(path: str, body: Any) -> None:
    gitlab = FakeGitLab(filled())
    gitlab.answer(API + path, 200, body)
    with pytest.raises(ConnectorContentError):
        await full(gitlab, CRED)


async def test_comments_are_part_of_the_hash_and_internal_notes_are_not() -> None:
    project = filled()
    project.thread(5, user_notes_count=1)
    project.notes["issues/5"] = [note(1, "first")]
    gitlab = FakeGitLab(project)
    hashes = [(await full(gitlab, CRED))[0]["issue:7#5"].content_hash]
    project.notes["issues/5"].append(note(2, "secret", internal=True))
    hashes.append((await full(gitlab, CRED))[0]["issue:7#5"].content_hash)
    project.notes["issues/5"][0]["body"] = "edited"
    hashes.append((await full(gitlab, CRED))[0]["issue:7#5"].content_hash)
    assert hashes[0] == hashes[1] != hashes[2]
