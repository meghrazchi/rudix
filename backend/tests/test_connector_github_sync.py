"""GitHub connector: full pass, delta, deletions, and cursors."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.github import files, walker
from app.domains.connectors.providers.github.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.github.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)
from tests.connector_github_support import (
    CONNECTION,
    NOW,
    ORG,
    START,
    FakeGitHub,
    FakeRepo,
    comment,
    credential,
    delta,
    full,
    later,
    needs_full_pass,
    user,
)

R = "acme/docs"
BASE = "/repos/Acme/Docs"


def repo_with_content() -> FakeRepo:
    repo = FakeRepo("Acme/Docs", 7)
    repo.commit({"README.md": "Hello", "docs/setup.md": "Setup", "src/app.py": "print()"})
    repo.issue(1, updated="2026-07-01T00:00:00Z")
    repo.issue(2, updated="2026-08-01T00:00:00Z", pull=True)
    repo.issue(3, updated="2025-01-01T00:00:00Z")
    return repo


async def test_contract_and_registration() -> None:
    github = FakeGitHub(repo_with_content())
    await run_adapter_contract_suite(
        github.adapter(),
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=credential(R),
    )
    assert PROVIDER_KEY == REGISTRATION.key == "github"
    assert type(ADAPTER) is type(github.adapter())
    assert ADAPTER._now().tzinfo is not None


@pytest.mark.parametrize("page_size", [1, 2, 100])
async def test_full_pass_then_repeat_and_empty_delta(page_size: int) -> None:
    github = FakeGitHub(repo_with_content())
    adapter = github.adapter()
    items, cursor = await full(adapter, credential(R), page_size=page_size)
    assert sorted(items) == [
        "file:acme/docs:README.md",
        "file:acme/docs:docs/setup.md",
        "issue:acme/docs#1",
        "issue:acme/docs#2",
    ]
    again, _ = await full(adapter, credential(R), page_size=7)
    assert {k: v.content_hash for k, v in items.items()} == {
        k: v.content_hash for k, v in again.items()
    }
    github.now = NOW + timedelta(hours=1)
    changes, cursor = await delta(adapter, credential(R), cursor, page_size=page_size)
    assert changes == {}
    assert "run" not in cursor


async def test_delta_reports_edits_renames_and_deletions() -> None:
    repo = repo_with_content()
    github = FakeGitHub(repo)
    adapter = github.adapter()
    before, cursor = await full(adapter, credential(R))
    repo.commit({"README.md": "Changed", "docs/guide.md": "Setup"})
    repo.issue(1, updated=later(1), state="closed")
    repo.issue(4, updated=later(1))
    github.now = NOW + timedelta(hours=2)
    changes, cursor = await delta(adapter, credential(R), cursor, page_size=1)
    assert sorted(changes) == [
        "file:acme/docs:README.md",
        "file:acme/docs:docs/guide.md",
        "file:acme/docs:docs/setup.md",
        "issue:acme/docs#1",
        "issue:acme/docs#4",
    ]
    assert changes["file:acme/docs:docs/setup.md"] is None
    # A renamed file keeps its text, so the hash is the same.
    assert (
        changes["file:acme/docs:docs/guide.md"].content_hash
        == before["file:acme/docs:docs/setup.md"].content_hash
    )
    assert changes["issue:acme/docs#1"].content_hash != before["issue:acme/docs#1"].content_hash
    github.now = NOW + timedelta(hours=3)
    assert (await delta(adapter, credential(R), cursor))[0] == {}


async def test_label_change_keeps_the_hash() -> None:
    repo = repo_with_content()
    github = FakeGitHub(repo)
    before, cursor = await full(github.adapter(), credential(R))
    repo.issue(1, updated=later(1), labels=[{"name": "later"}, {"name": None}, "odd"])
    changes, _ = await delta(github.adapter(), credential(R), cursor)
    item = changes["issue:acme/docs#1"]
    assert item.metadata["labels"] == ["later"]
    assert item.content_hash == before["issue:acme/docs#1"].content_hash


async def test_force_push_uses_the_old_tree_and_a_lost_commit_a_full_pass() -> None:
    repo = repo_with_content()
    github = FakeGitHub(repo)
    _, cursor = await full(github.adapter(), credential(R))
    old = repo.head
    assert old is not None
    repo.commit({"docs/setup.md": "Setup"})
    changes, _ = await delta(github.adapter(), credential(R), cursor)
    assert changes == {"file:acme/docs:README.md": None}
    github.answer(f"{BASE}/git/commits/{old}", 422)
    assert await needs_full_pass(github.adapter(), credential(R), cursor)
    del github.overrides[f"{BASE}/git/commits/{old}"], repo.commits[old]
    assert await needs_full_pass(github.adapter(), credential(R), cursor)
    github.answer(f"{BASE}/git/commits/{old}", 418)
    with pytest.raises(ConnectorContentError):
        await delta(github.adapter(), credential(R), cursor)


async def test_empty_and_emptied_repository() -> None:
    repo = FakeRepo("Acme/Docs", 7)
    github = FakeGitHub(repo)
    items, cursor = await full(github.adapter(), credential(R))
    assert items == {}
    repo.commit({"README.md": "Hello"})
    changes, cursor = await delta(github.adapter(), credential(R), cursor)
    assert list(changes) == ["file:acme/docs:README.md"]
    repo.head = None
    changes, _ = await delta(github.adapter(), credential(R), cursor)
    assert changes == {"file:acme/docs:README.md": None}


async def test_becoming_private_sends_every_item_again() -> None:
    repo = repo_with_content()
    repo.private = False
    github = FakeGitHub(repo)
    items, cursor = await full(github.adapter(), credential(R))
    assert {i.access.mode for i in items.values()} == {ItemAccessMode.public_in_source}
    repo.private = True
    # Much later: issues that left the history window must lose public access too.
    github.now = NOW + timedelta(days=300)
    changes, cursor = await delta(github.adapter(), credential(R), cursor)
    assert set(changes) == set(items)
    assert {i.access.mode for i in changes.values()} == {ItemAccessMode.restricted}
    repo.people = None
    changes, cursor = await delta(github.adapter(), credential(R), cursor)
    assert set(changes) == set(items)
    assert {i.access.mode for i in changes.values()} == {ItemAccessMode.unknown}
    assert (await delta(github.adapter(), credential(R), cursor))[0] == {}


async def test_changed_selection_or_replaced_repository_needs_a_full_pass() -> None:
    repo = repo_with_content()
    github = FakeGitHub(repo)
    _, cursor = await full(github.adapter(), credential(R))
    changed = credential(R, include_source_code=True)
    assert await needs_full_pass(github.adapter(), changed, cursor)
    assert await needs_full_pass(github.adapter(), credential(R), {"token": "old shape"})
    repo.id = 8
    assert await needs_full_pass(github.adapter(), credential(R), cursor)


async def test_settings_changed_during_a_full_pass_stop_it() -> None:
    adapter = FakeGitHub(repo_with_content()).adapter()
    context = {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "page_size": 1,
    }
    page = await adapter.list_items(**context, decrypted_credential=credential(R), cursor={})
    with pytest.raises(ConnectorContentError, match="settings changed"):
        await adapter.list_items(
            **context,
            decrypted_credential=credential(R, include_issues=False),
            cursor=page.next_cursor or {},
        )


async def test_selection_options() -> None:
    github = FakeGitHub(repo_with_content(), FakeRepo("acme/other", 9))
    adapter = github.adapter()
    items, _ = await full(adapter, credential(R, include_issues="false", include_source_code=True))
    assert "file:acme/docs:src/app.py" in items
    assert "issue:acme/docs#1" not in items and "issue:acme/docs#2" in items
    items, _ = await full(adapter, credential(R, include_pull_requests=False, history_months=36))
    assert {"issue:acme/docs#1", "issue:acme/docs#3"} < set(items)
    assert "issue:acme/docs#2" not in items
    items, _ = await full(
        adapter, credential(R, "acme/other", include_issues=False, include_pull_requests=False)
    )
    assert all(key.startswith("file:acme/docs:") for key in items)
    # A job for one source reads only that repository.
    assert (await full(adapter, credential(R), source="acme/other"))[0] == {}


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({"repositories": []}, "No GitHub repository"),
        ({"repositories": "acme/docs"}, "No GitHub repository"),
        ({"repositories": ["https://github.com/acme/docs"]}, "owner/name"),
        ({"repositories": ["acme/.."]}, "owner/name"),
        ({"repositories": [f"acme/r{i}" for i in range(501)]}, "At most"),
        ({"history_months": 0}, "history_months"),
        ({"history_months": "many"}, "history_months"),
        ({"include_issues": "maybe"}, "include_issues"),
    ],
)
async def test_bad_settings_fail_before_any_request(config: dict[str, Any], message: str) -> None:
    github = FakeGitHub()
    with pytest.raises(ConnectorContentError, match=message):
        await full(github.adapter(), {**credential(R), **config})
    assert github.requests == []


async def test_unreadable_repository_stops_the_full_pass() -> None:
    github = FakeGitHub(repo_with_content())
    with pytest.raises(ConnectorPermissionError):
        await full(github.adapter(), credential(R, "acme/hidden", history_months=""))


async def test_many_issues_of_the_same_second() -> None:
    repo = FakeRepo("Acme/Docs", 7)
    for number in range(1, 8):
        repo.issue(number)
    repo.issue(8, updated="2026-06-02T00:00:00Z")
    items, _ = await full(FakeGitHub(repo).adapter(), credential(R), page_size=2)
    assert len(items) == 8


async def test_issue_list_that_never_ends_or_runs_back_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(walker, "MAX_SAME_TIME_PAGES", 5)
    github = FakeGitHub(FakeRepo("Acme/Docs", 7))
    github.answer(f"{BASE}/issues", 200, [], link='<x>; rel="next"')
    with pytest.raises(ConnectorContentError, match="repeats"):
        await full(github.adapter(), credential(R))
    github.answer(
        f"{BASE}/issues",
        200,
        [{"number": 1, "updated_at": "2020-01-01T00:00:00Z", "created_at": START, "comments": 0}],
        link='<x>; rel="next"',
    )
    with pytest.raises(ConnectorContentError, match="repeats"):
        await full(github.adapter(), credential(R))


async def test_issue_removed_during_the_pass() -> None:
    repo = repo_with_content()
    repo.issues[1]["comments"] = 1
    github = FakeGitHub(repo)
    _, cursor = await full(github.adapter(), credential(R))
    repo.issue(1, updated=later(1), comments=1)
    github.answer(f"{BASE}/issues/1/comments", 404)
    # The issue still exists: the failed call must not pass as a deletion.
    with pytest.raises(ConnectorPermissionError):
        await full(github.adapter(), credential(R))
    for status in (404, 410, 301):
        github.answer(f"{BASE}/issues/1", status)
        assert "issue:acme/docs#1" not in (await full(github.adapter(), credential(R)))[0]
        assert (await delta(github.adapter(), credential(R), cursor))[0] == {
            "issue:acme/docs#1": None
        }
    github.answer(f"{BASE}/issues/1", 418)
    with pytest.raises(ConnectorContentError):
        await full(github.adapter(), credential(R))


def tree(entries: list[Any], truncated: object = False) -> dict[str, Any]:
    return {"tree": entries, "truncated": truncated}


def blob(path: str, **extra: Any) -> dict[str, Any]:
    return {"path": path, "mode": "100644", "type": "blob", "sha": "b", "size": 5, **extra}


async def test_large_tree_is_read_in_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = repo_with_content()
    github = FakeGitHub(repo)
    root = f"{BASE}/git/trees/tree-{repo.head}"

    def answer(request: httpx.Request) -> httpx.Response:
        if "recursive" in request.url.params:
            return httpx.Response(200, json=tree([blob("cut.md")], True))
        return httpx.Response(
            200, json=tree([blob("a.md"), {"path": "docs", "type": "tree", "sha": "sub"}])
        )

    github.overrides[root] = answer
    github.answer(f"{BASE}/git/trees/sub", 200, tree([blob("b.md")]))
    config = credential(R, include_issues=False, include_pull_requests=False)
    items, _ = await full(github.adapter(), config)
    assert sorted(items) == ["file:acme/docs:a.md", "file:acme/docs:docs/b.md"]
    monkeypatch.setattr(files, "MAX_TREE_REQUESTS", 2)
    with pytest.raises(ConnectorContentError, match="too many files"):
        await full(github.adapter(), config)
    github.answer(root, 200, tree([], True))
    with pytest.raises(ConnectorContentError, match="too many files"):
        await full(github.adapter(), config)


async def test_unwanted_files_are_left_out() -> None:
    repo = repo_with_content()
    github = FakeGitHub(repo)
    github.answer(
        f"{BASE}/git/trees/tree-{repo.head}",
        200,
        tree(
            [
                blob("LICENSE"),
                blob("Readme"),
                blob("node_modules/x/readme.md"),
                blob("link.md", mode="120000"),
                blob("empty.md", size=0),
                blob("huge.md", size=files.MAX_FILE_BYTES + 1),
                blob("app.min.js"),
                blob("app.js"),
                blob("photo.png"),
                blob("a" * 900 + ".md"),
                blob("\u00e4" * 300 + ".md"),
                {"path": "docs", "type": "tree", "mode": "040000", "sha": "t"},
            ]
        ),
    )
    items, _ = await full(
        github.adapter(),
        credential(R, include_issues=False, include_pull_requests=False, include_source_code=True),
    )
    assert sorted(items) == ["file:acme/docs:Readme", "file:acme/docs:app.js"]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("", []),
        ("", {"id": 7}),
        ("", {"id": "7", "full_name": "a/b", "default_branch": "main"}),
        ("/git/ref/heads/main", {"object": {}}),
        ("/git/commits/{head}", {"tree": {}, "committer": {}}),
        ("/git/trees/tree-{head}", {"tree": []}),
        ("/issues", {"message": "odd"}),
        ("/issues", [{"title": "no number", "comments": 0}]),
        ("/issues", [{"number": 1, "comments": 0, "created_at": "soon"}]),
    ],
)
async def test_answers_without_needed_fields_are_errors(path: str, body: Any) -> None:
    repo = repo_with_content()
    github = FakeGitHub(repo)
    base = BASE if path else "/repos/acme/docs"
    github.answer(base + path.replace("{head}", str(repo.head)), 200, body)
    with pytest.raises(ConnectorContentError):
        await full(github.adapter(), credential(R))


async def test_branch_lookup_error_is_not_an_empty_repository() -> None:
    github = FakeGitHub(repo_with_content())
    github.answer(f"{BASE}/git/ref/heads/main", 418)
    with pytest.raises(ConnectorContentError):
        await full(github.adapter(), credential(R))


async def test_comments_are_part_of_the_hash() -> None:
    repo = repo_with_content()
    repo.issue(5, comments=1)
    repo.lists["issues/5/comments"] = [comment(1, "first")]
    github = FakeGitHub(repo)
    one, _ = await full(github.adapter(), credential(R))
    repo.lists["issues/5/comments"][0]["body"] = "edited"
    two, _ = await full(github.adapter(), credential(R))
    repo.lists["issues/5/comments"].append(comment(2, "beep", user=user("ci", 3, "Bot")))
    three, _ = await full(github.adapter(), credential(R))
    hashes = [run["issue:acme/docs#5"].content_hash for run in (one, two, three)]
    assert hashes[0] != hashes[1] == hashes[2]
