"""Bitbucket connector: full pass, delta, deletions, cursors, and lists that misbehave."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.bitbucket import files, walker
from app.domains.connectors.providers.bitbucket.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.bitbucket.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)
from tests.test_connector_bitbucket_support import (
    CONNECTION,
    HOST,
    KEY,
    NOW,
    ORG,
    REPO,
    START,
    FakeBitbucket,
    FakeRepo,
    comment,
    context,
    credential,
    delta,
    directory,
    entry,
    full,
    key,
    later,
    needs_full_pass,
    person,
)

CRED = credential()
ONLY_FILES = credential(include_pull_requests=False)


def file(path: str) -> str:
    return f"file:{KEY}:{path}"


def pull(number: int) -> str:
    return f"pull_request:{KEY}#{number}"


def filled() -> FakeRepo:
    repo = FakeRepo()
    repo.commit({"README.md": "Hello", "docs/setup.md": "Setup", "src/deep/app.py": "x"})
    repo.pull(1, updated_on="2026-07-01T00:00:00.000001+00:00")
    repo.pull(2, state="DECLINED")
    repo.pull(3, updated_on="2025-01-01T00:00:00.000000+00:00")
    return repo


EVERYTHING = {file("README.md"), file("docs/setup.md"), pull(1), pull(2)}


async def test_contract_and_registration() -> None:
    await run_adapter_contract_suite(
        FakeBitbucket(filled()).adapter(),
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=CRED,
    )
    assert PROVIDER_KEY == REGISTRATION.key == "bitbucket"
    assert REGISTRATION.oauth is not None
    assert not [s for s in REGISTRATION.oauth.allowed_scopes if ":" in s], "read-only scopes"
    assert REGISTRATION.oauth.endpoint_params == {}
    assert ADAPTER._now().tzinfo is not None


@pytest.mark.parametrize("page_size", [1, 2, 100])
async def test_full_pass_then_repeat_and_quiet_delta(page_size: int) -> None:
    service = FakeBitbucket(filled())
    items, cursor = await full(service, CRED, page_size=page_size)
    assert set(items) == EVERYTHING
    again, _ = await full(service, CRED, page_size=7)
    assert {k: i.content_hash for k, i in again.items()} == {
        k: i.content_hash for k, i in items.items()
    }
    service.now = NOW + timedelta(hours=1)
    service.requests.clear()
    changes, cursor = await delta(service, CRED, cursor, page_size=page_size)
    assert changes == {} and "run" not in cursor
    assert len(service.requests) == 4, "repository, readers, branch, pull requests"


@pytest.mark.parametrize("page_size", [1, 100])
async def test_delta_reports_edits_renames_and_deletions(page_size: int) -> None:
    repo = filled()
    service = FakeBitbucket(repo)
    before, cursor = await full(service, CRED)
    repo.commit({"README.md": "Changed", "guide/a/b.md": "Setup", "src/deep/app.py": "y"})
    repo.pull(1, updated_on=later(1), state="MERGED")
    repo.pull(4, updated_on=later(1))
    service.now = NOW + timedelta(hours=2)
    changes, cursor = await delta(service, CRED, cursor, page_size=page_size)
    assert set(changes) == {
        file("README.md"),
        file("docs/setup.md"),
        file("guide/a/b.md"),
        pull(1),
        pull(4),
    }
    assert changes[file("docs/setup.md")] is None
    # A moved file keeps its text, so the hash is the same.
    moved = changes[file("guide/a/b.md")]
    assert moved.content_hash == before[file("docs/setup.md")].content_hash
    assert moved.provider_parent_id == f"folder:{KEY}:guide/a"
    assert changes[pull(1)].content_hash != before[pull(1)].content_hash
    service.now = NOW + timedelta(hours=3)
    assert (await delta(service, CRED, cursor))[0] == {}


async def test_many_changes_come_in_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files, "_DIFF_PAGE_SIZE", 10)
    repo = FakeRepo()
    repo.commit({f"a{number:02}.md": "x" for number in range(30)})
    service = FakeBitbucket(repo)
    items, cursor = await full(service, ONLY_FILES, page_size=4)
    assert len(items) == 30
    repo.commit({f"a{number:02}.md": "y" for number in range(25)})
    changes, _ = await delta(service, ONLY_FILES, cursor, page_size=4)
    assert len(changes) == 30 and sum(item is None for item in changes.values()) == 5


async def test_which_side_of_a_comparison_is_the_old_one_does_not_matter() -> None:
    repo = FakeRepo()
    repo.commit({"old.md": "x", "same.md": "x"})
    service = FakeBitbucket(repo)
    _, cursor = await full(service, ONLY_FILES)
    first = repo.head
    repo.commit({"new.md": "x", "same.md": "x"})
    sides = [{"old": {"path": "new.md"}, "new": {"path": "old.md"}}]
    service.answer(f"{REPO}/diffstat/{repo.head}..{first}", 200, {"values": sides})
    changes, _ = await delta(service, ONLY_FILES, cursor)
    assert changes[file("old.md")] is None and changes[file("new.md")] is not None


async def test_a_file_that_becomes_a_folder_or_a_link() -> None:
    repo = FakeRepo()
    repo.commit({"notes.md": "a file", "b.md": "a file"})
    service = FakeBitbucket(repo)
    _, cursor = await full(service, ONLY_FILES)
    repo.commit({"notes.md/inner.md": "text", "b.md": "notes.md"})
    linked = httpx.Response(200, json=entry("b.md", attributes=["link"]))
    service.overrides[f"{REPO}/src/{repo.head}/b.md"] = lambda _: linked
    changes, _ = await delta(service, ONLY_FILES, cursor)
    assert changes[file("notes.md")] is None and changes[file("b.md")] is None
    assert changes[file("notes.md/inner.md")] is not None


async def test_lost_access_during_a_delta_is_no_deletion() -> None:
    repo = filled()
    service = FakeBitbucket(repo)
    _, cursor = await full(service, ONLY_FILES)
    repo.commit({"README.md": "Changed", "docs/setup.md": "Changed"})
    for path in ("src", "commit"):
        for name in ("", "/README.md", "/docs/setup.md"):
            service.answer(f"{REPO}/{path}/{repo.head}{name}", 404)
    with pytest.raises(ConnectorPermissionError):
        await delta(service, ONLY_FILES, cursor)


async def test_a_lost_commit_or_branch_needs_a_full_pass() -> None:
    repo = filled()
    service = FakeBitbucket(repo)
    _, cursor = await full(service, CRED)
    old = repo.head
    repo.commit({"docs/setup.md": "New"})
    service.answer(f"{REPO}/diffstat/{repo.head}..{old}", 555)
    assert await needs_full_pass(service, CRED, cursor)
    service.overrides.clear()
    del repo.commits[old]  # after a force push
    assert await needs_full_pass(service, CRED, cursor)
    repo.fields["mainbranch"] = None
    assert await needs_full_pass(service, CRED, cursor)


async def test_an_empty_repository_gets_its_first_files() -> None:
    repo = FakeRepo()
    service = FakeBitbucket(repo)
    items, cursor = await full(service, CRED)
    assert items == {}
    repo.commit({"README.md": "Hello"})
    assert list((await delta(service, CRED, cursor))[0]) == [file("README.md")]


async def test_changed_access_sends_every_item_again() -> None:
    repo = filled()
    repo.fields["is_private"] = False
    service = FakeBitbucket(repo)
    items, cursor = await full(service, CRED)
    assert {i.access.mode for i in items.values()} == {ItemAccessMode.public_in_source}
    repo.fields["is_private"] = True
    repo.commit({"README.md": "Hello"})
    # Much later: pull requests that left the history window must lose public access too.
    service.now = NOW + timedelta(days=300)
    changes, cursor = await delta(service, CRED, cursor)
    assert set(changes) == EVERYTHING and changes.pop(file("docs/setup.md")) is None
    assert {i.access.mode for i in changes.values()} == {ItemAccessMode.restricted}
    repo.people = None
    changes, cursor = await delta(service, CRED, cursor)
    assert set(changes) == EVERYTHING - {file("docs/setup.md")}
    assert {i.access.mode for i in changes.values()} == {ItemAccessMode.unknown}
    repo.people = [person(1)]
    changes, _ = await delta(service, CRED, cursor)
    assert {i.access.mode for i in changes.values()} == {ItemAccessMode.restricted}


async def test_changed_selection_needs_a_full_pass() -> None:
    service = FakeBitbucket(filled())
    _, cursor = await full(service, CRED)
    assert await needs_full_pass(service, credential(include_source_code=True), cursor)
    assert await needs_full_pass(service, CRED, {"token": "old shape"})
    page = await service.adapter().list_items(**context(CRED), cursor={}, page_size=1)
    with pytest.raises(ConnectorContentError, match="settings changed"):
        await service.adapter().list_items(
            **context(ONLY_FILES), cursor=page.next_cursor or {}, page_size=1
        )


async def test_selection_options() -> None:
    other = FakeRepo(9, "acme/other")
    service = FakeBitbucket(filled(), other)
    both = credential(KEY, key(9), include_source_code="true", include_pull_requests="false")
    items, _ = await full(service, both)
    assert set(items) == {file("README.md"), file("docs/setup.md"), file("src/deep/app.py")}
    items, _ = await full(service, credential(include_files=False, history_months=36))
    assert set(items) == {pull(1), pull(2), pull(3)}
    # A job for one source reads only that repository.
    assert (await full(service, CRED, source=key(9)))[0] == {}


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({"repositories": []}, "No Bitbucket repository"),
        ({"repositories": KEY}, "No Bitbucket repository"),
        ({"repositories": ["acme/docs"]}, "from the list"),
        ({"repositories": [key(n) for n in range(1, 502)]}, "At most"),
        (
            {"repositories": [KEY, key(7, "22222222-2222-4222-8222-222222222222")]},
            "several workspaces",
        ),
        ({"history_months": 0}, "history_months"),
        ({"history_months": "many"}, "history_months"),
        ({"include_files": "maybe"}, "include_files"),
        ({"include_files": False, "include_pull_requests": False}, "at least one kind"),
    ],
)
async def test_bad_settings_fail_before_any_request(config: dict[str, Any], message: str) -> None:
    service = FakeBitbucket()
    with pytest.raises(ConnectorContentError, match=message):
        await full(service, {**CRED, **config})
    assert service.requests == []


async def test_unreadable_repository_stops_the_full_pass() -> None:
    with pytest.raises(ConnectorPermissionError):
        await full(FakeBitbucket(filled()), credential(KEY, key(8), history_months=""))


# -- the list of files ---------------------------------------------------------------------------


async def test_deep_folders_are_opened_later() -> None:
    repo = FakeRepo()
    deep = "/".join(f"d{level}" for level in range(1, 13))
    repo.commit(
        {
            "a.md": "x",
            "d1/b.md": "x",
            f"{deep}/end.md": "x",
            f"node_modules/{deep}/no.md": "x",
        }
    )
    service = FakeBitbucket(repo)
    wanted = {file("a.md"), file("d1/b.md"), file(f"{deep}/end.md")}
    assert set((await full(service, ONLY_FILES))[0]) == wanted
    # Bitbucket gives up on deep lists: fewer levels are asked for until it answers.
    service.most_levels = 2
    service.requests.clear()
    assert set((await full(service, ONLY_FILES, page_size=1))[0]) == wanted
    depths = [r.url.params["max_depth"] for r in service.requests if "max_depth" in r.url.params]
    assert depths[:3] == ["10", "5", "2"] and set(depths[2:]) == {"2"}
    service.most_levels = 0
    with pytest.raises(ConnectorProviderUnavailableError, match="555"):
        await full(service, ONLY_FILES)


async def test_giving_up_in_the_middle_starts_the_folder_again() -> None:
    """Folders already waiting below it are found again, others stay."""
    repo = FakeRepo()
    repo.commit({"a/b/c.md": "x", "z/y.md": "x"})
    service = FakeBitbucket(repo)
    page = await service.adapter().list_items(**context(ONLY_FILES), cursor={}, page_size=1)
    place = {"folders": ["a", "a/b", "z"], "depth": 4, "next": None, "skip": 0}
    running = page.next_cursor or {}
    running["run"]["at"] = place
    service.most_levels = 2
    found = set()
    while page.has_more:
        page = await service.adapter().list_items(
            **context(ONLY_FILES), cursor=running, page_size=9
        )
        found |= {item.provider_item_id for item in page.items}
        running = page.next_cursor or {}
    assert found == {file("a/b/c.md"), file("z/y.md")}
    opened = [r.url.path.partition(repo.head)[2] for r in service.asked("/src/")][-6:]
    assert opened.count("/a/b") == 0


async def test_unwanted_files_are_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    names = ["LICENSE", "Readme", "node_modules/x/readme.md", "app.min.js", "app.js", "photo.png"]
    names += ["a" * 900 + ".md", "\u00e4" * 300 + ".md", "docs/../up.md"]
    odd = [
        entry("link.md", attributes=["link"]),
        entry("lfs.md", attributes=["lfs"]),
        entry("empty.md", size=0),
        entry("huge.md", size=10**9),
        entry("docs", type="commit_directory"),
    ]
    repo = FakeRepo()
    repo.commit({"Readme": "x", "app.js": "x", "bare.md": "x"})
    service = FakeBitbucket(repo)
    bare = {"type": "commit_file", "path": "bare.md", "attributes": None}
    rows = [*map(entry, names), *odd, bare]
    service.answer(f"{REPO}/src/{repo.head}/", 200, {"values": rows})
    items, _ = await full(service, credential(include_source_code=True))
    assert set(items) == {file("Readme"), file("app.js"), file("bare.md")}
    monkeypatch.setattr(files, "MAX_WAITING_FOLDERS", 1)
    monkeypatch.setattr(files, "MAX_DEPTH", 1)
    folders = [directory("a"), directory("b")]
    service.answer(f"{REPO}/src/{repo.head}/", 200, {"values": folders})
    with pytest.raises(ConnectorContentError, match="too many folders"):
        await full(service, CRED)


async def test_pages_without_wanted_files_are_skipped_in_one_call() -> None:
    repo = FakeRepo()
    repo.commit({**{f"a{n:03}.png": "x" for n in range(250)}, "z.md": "text"})
    service = FakeBitbucket(repo)
    page = await service.adapter().list_items(**context(CRED), cursor={}, page_size=2)
    assert [item.provider_item_id for item in page.items] == [file("z.md")]


async def test_one_page_makes_a_bounded_number_of_calls() -> None:
    repo = FakeRepo()
    repo.commit({f"a{number:03}.md": "x" for number in range(60)})
    service = FakeBitbucket(repo)
    page = await service.adapter().list_items(**context(CRED), cursor={}, page_size=100)
    assert len(page.items) == 20 and len(service.requests) == files.MAX_CALLS_BEFORE_FILE
    assert len((await full(service, CRED))[0]) == 60


# -- pull requests -------------------------------------------------------------------------------


async def test_many_pull_requests_of_the_same_moment() -> None:
    repo = FakeRepo()
    for number in range(1, 26):
        repo.pull(number)
    repo.pull(26, updated_on="2026-06-02T00:00:00.000000+00:00")
    repo.pull(27, updated_on="2026-06-03T00:00:00.000000+00:00")
    service = FakeBitbucket(repo)
    assert len((await full(service, CRED, page_size=2))[0]) == 27


async def test_pull_requests_that_change_while_they_are_listed() -> None:
    repo = FakeRepo()
    for number in range(1, 15):
        repo.pull(number, updated_on=f"2026-06-{number:02}T00:00:00.000000+00:00")
    service = FakeBitbucket(repo)
    page = await service.adapter().list_items(**context(CRED), cursor={}, page_size=1)
    seen = {item.provider_item_id for item in page.items}
    assert len(seen) == 10
    repo.pull(1, updated_on=later(-1))  # moves to the end and pulls the others forward
    while page.has_more:
        page = await service.adapter().list_items(
            **context(CRED), cursor=page.next_cursor or {}, page_size=1
        )
        seen |= {item.provider_item_id for item in page.items}
    assert seen == {pull(number) for number in range(1, 15)}


async def test_an_unsorted_list_is_not_trusted() -> None:
    service = FakeBitbucket(FakeRepo())
    rows = [
        {"id": 1, "comment_count": 0, "created_on": START, "updated_on": later(0)},
        {"id": 2, "comment_count": 0, "created_on": START, "updated_on": START},
    ]
    service.answer(f"{REPO}/pullrequests", 200, {"values": rows})
    with pytest.raises(ConnectorContentError, match="another order"):
        await full(service, CRED)


async def test_an_empty_page_with_a_next_one_is_not_the_end() -> None:
    service = FakeBitbucket(FakeRepo())
    asked: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        more = {"next": f"{HOST}/2.0/x"} if len(asked) == 1 else {}
        return httpx.Response(200, json={"values": [], **more})

    service.overrides[f"{REPO}/pullrequests"] = service.overrides["/2.0/x"] = answer
    await full(service, CRED)
    assert len(asked) == 2


async def test_a_list_that_repeats_itself_is_stopped() -> None:
    service = FakeBitbucket(FakeRepo())
    again = {"values": [], "next": f"{HOST}/2.0/x"}
    service.answer(f"{REPO}/pullrequests", 200, again)
    service.answer("/2.0/x", 200, again)
    with pytest.raises(ConnectorContentError, match="repeats a list"):
        await full(service, CRED)


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("", []),
        ("", {"uuid": "{x}", "full_name": "acme/docs", "is_private": False}),
        ("", {**FakeRepo().fields, "full_name": "acme/../<x>"}),
        ("", {**FakeRepo().fields, "full_name": None}),
        ("", {**FakeRepo().fields, "mainbranch": {"name": 'a"b'}}),
        ("/refs/branches", {"values": [{"name": "main", "target": {}}]}),
        ("/refs/branches", {"values": [{"name": "main"}]}),
        ("/pullrequests", {"message": "odd"}),
        ("/pullrequests", {"values": ["odd"]}),
        ("/pullrequests", {"values": [{"title": "no number", "comment_count": 0}]}),
        ("/pullrequests", {"values": [{"id": 1, "comment_count": 0, "created_on": "soon"}]}),
    ],
)
async def test_answers_without_needed_fields_are_errors(path: str, body: Any) -> None:
    service = FakeBitbucket(filled())
    service.answer(REPO + path, 200, body)
    with pytest.raises(ConnectorContentError):
        await full(service, CRED)


async def test_file_lists_without_needed_fields_are_errors() -> None:
    repo = filled()
    service = FakeBitbucket(repo)
    _, cursor = await full(service, CRED)
    old = repo.head
    repo.commit({"a.md": "x"})
    for odd in ({}, {"old": None, "new": None}, {"new": {"path": ""}}):
        service.answer(f"{REPO}/diffstat/{repo.head}..{old}", 200, {"values": [odd]})
        with pytest.raises(ConnectorContentError):
            await delta(service, CRED, cursor)
    service.answer(f"{REPO}/src/{repo.head}/", 200, {"values": [{"type": "commit_file"}]})
    with pytest.raises(ConnectorContentError):
        await full(service, CRED)


async def test_comments_are_part_of_the_hash_and_drafts_are_not() -> None:
    repo = filled()
    repo.pull(5, comment_count=1)
    repo.comments[5] = [comment("first")]
    service = FakeBitbucket(repo)
    hashes = [(await full(service, CRED))[0][pull(5)].content_hash]
    repo.comments[5].append(comment("draft", pending=True))
    hashes.append((await full(service, CRED))[0][pull(5)].content_hash)
    repo.comments[5][0]["content"] = {"raw": "edited"}
    hashes.append((await full(service, CRED))[0][pull(5)].content_hash)
    assert hashes[0] == hashes[1] != hashes[2]


async def test_many_quiet_repositories_fit_in_few_pages() -> None:
    repos = [FakeRepo(number, f"acme/r{number}") for number in range(1, 31)]
    service = FakeBitbucket(*repos)
    cred = credential(*(key(number) for number in range(1, 31)))
    adapter, cursor, pages = service.adapter(), {}, 0
    while "repos" not in cursor or "run" in cursor:
        page = await adapter.list_items(**context(cred), cursor=cursor, page_size=100)
        cursor, pages = page.next_cursor or {}, pages + 1
    assert pages <= 12 and walker.MAX_CALLS_BEFORE_STEP == 10
