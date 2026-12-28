"""Azure DevOps connector: full passes, deltas, removals, and what forces a new full pass."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest

from app.domains.connectors.providers.azure_devops import walker
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from app.models.enums import ExternalItemVisibility
from tests.test_connector_azure_devops_fake import (
    KEY,
    OLD,
    ORG_ID,
    P1,
    P2,
    R1,
    R2,
    START,
    W1,
    FakeAzure,
    arguments,
    comment,
    credential,
    delta,
    full_pass,
    later,
)

README = f"file:{KEY}:{R1}:/README.md"
HOME = f"page:{KEY}:{W1}:/Home.md"
PULLS = {"include_pull_requests": True}


def ticket(number: int, project: str = P1) -> str:
    return f"workitem:acme/{project}:{number}"


@pytest.fixture
def azure() -> FakeAzure:
    fake = FakeAzure()
    fake.repo()
    fake.wiki()
    fake.comments[2] = [comment(1, "<b>Me too</b>")]
    fake.item(1)
    fake.item(2)
    fake.item(3, changed=OLD)
    return fake


async def test_contract(azure: FakeAzure) -> None:
    await run_adapter_contract_suite(
        azure.adapter(), organization_id=ORG_ID, connection_id=ORG_ID, credential=credential()
    )


@pytest.mark.parametrize("page_size", [1, 2, 10])
async def test_a_full_pass_finds_all_and_a_quiet_delta_nothing(
    azure: FakeAzure, page_size: int
) -> None:
    adapter = azure.adapter()
    items, cursor = await full_pass(adapter, page_size=page_size)
    assert set(items) == {README, HOME, ticket(1), ticket(2)}
    assert {item.access.mode for item in items.values()} == {ItemAccessMode.unknown}
    assert {item.visibility for item in items.values()} == {ExternalItemVisibility.restricted}
    assert "Me too" not in str(cursor) and "Hello" not in str(cursor)
    again, _ = await full_pass(azure.adapter(), page_size=page_size)
    assert {k: v.content_hash for k, v in again.items()} == {
        k: v.content_hash for k, v in items.items()
    }
    assert (await delta(adapter, cursor, page_size=page_size))[0] == {}


async def test_changes_arrive_with_the_next_delta(azure: FakeAzure) -> None:
    adapter = azure.adapter()
    before, cursor = await full_pass(adapter)
    azure.now += timedelta(hours=1)
    azure.commit(R1, {"/README.md": "Hello", "/new.txt": "New"})
    azure.commit(W1, {"/Other.md": "Start"})
    azure.comments[1] = [comment(5, "Now a comment")]
    azure.item(1, changed=later(30))
    azure.item(4, changed=later(31))
    del azure.items[2]
    azure.bin = [2]
    changes, cursor = await delta(adapter, cursor, page_size=2)
    assert changes is not None
    assert {key for key, item in changes.items() if item is None} == {HOME, ticket(2)}
    assert set(changes) == {
        f"file:{KEY}:{R1}:/new.txt",
        f"page:{KEY}:{W1}:/Other.md",
        HOME,
        ticket(1),
        ticket(2),
        ticket(4),
    }
    edited = changes[ticket(1)]
    assert edited is not None and edited.content_hash != before[ticket(1)].content_hash
    azure.now += timedelta(hours=1)
    assert (await delta(adapter, cursor))[0] == {}


async def test_what_is_deleted_during_a_full_pass_is_removed_by_the_next_delta(
    azure: FakeAzure,
) -> None:
    """A full pass cannot report a deletion, so it must not count it as reported."""
    adapter, cursor, seen = azure.adapter(), {}, False
    while True:
        page = await adapter.list_items(**arguments(credential(), cursor, 1))
        if not page.has_more:
            break
        cursor = page.next_cursor or {}
        if not seen and any(item.provider_item_id == ticket(1) for item in page.items):
            seen = True
            del azure.items[1]
            azure.bin = [1]
    assert seen
    assert (await delta(adapter, cursor))[0] == {ticket(1): None}


async def test_an_item_that_goes_between_list_and_read(azure: FakeAzure) -> None:
    adapter = azure.adapter()
    _, cursor = await full_pass(adapter)
    azure.now += timedelta(hours=1)
    azure.item(1, changed=later(5))
    azure.answer("/workitemsbatch", 200, {"value": [None]})
    assert (await delta(adapter, cursor))[0] == {ticket(1): None}
    # The full pass leaves it out and goes on.
    assert set((await full_pass(azure.adapter()))[0]) == {README, HOME}


async def test_an_item_that_goes_before_its_comments_are_read(azure: FakeAzure) -> None:
    def gone(_: httpx.Request) -> httpx.Response:
        azure.items.pop(2, None)
        return azure.missing()

    azure.overrides["/2/comments"] = gone
    assert ticket(2) not in (await full_pass(azure.adapter()))[0]


async def test_foreign_items_are_refused(azure: FakeAzure) -> None:
    azure.answer("/workitemsbatch", 200, {"value": [{"id": 99, "fields": {}}]})
    with pytest.raises(ConnectorContentError, match="other work items"):
        await full_pass(azure.adapter())


async def test_many_deletions_take_several_pages(
    azure: FakeAzure, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(walker, "MAX_DELETIONS_PER_PAGE", 2)
    adapter = azure.adapter()
    azure.bin = [50, 51]
    _, cursor = await full_pass(adapter)
    azure.bin = [51, 60, 61, 62]  # 50 was restored
    changes, cursor = await delta(adapter, cursor)
    assert changes == {ticket(n): None for n in (60, 61, 62)}
    assert cursor["projects"][KEY]["bin"] == [51, 60, 61, 62]


async def test_an_unreadable_recycle_bin_removes_nothing(azure: FakeAzure) -> None:
    adapter = azure.adapter()
    _, cursor = await full_pass(adapter)
    azure.answer("/recyclebin", 403)
    changes, cursor = await delta(adapter, cursor)
    assert changes == {} and cursor["projects"][KEY]["bin"] is None
    del azure.overrides["/recyclebin"]
    azure.bin = [1]
    # What was deleted meanwhile is not known any more, so only a full pass may decide.
    assert (await delta(adapter, cursor))[0] == {}


# -- access ----------------------------------------------------------------------------------------


async def test_a_public_project_that_is_closed_sends_every_item_again(azure: FakeAzure) -> None:
    azure.projects[P1]["visibility"] = "public"
    azure.pull(1)
    adapter, config = azure.adapter(), credential(**PULLS)
    items, cursor = await full_pass(adapter, config)
    assert {item.access.mode for item in items.values()} == {ItemAccessMode.public_in_source}
    assert {item.visibility for item in items.values()} == {ExternalItemVisibility.org_wide}
    azure.projects[P1]["visibility"] = "private"
    azure.now += timedelta(hours=3)
    changes, _ = await delta(adapter, cursor, config)
    assert changes is not None and set(changes) == set(items) and len(items) == 5
    for key, item in changes.items():
        assert item is not None and item.access.mode is ItemAccessMode.unknown
        assert item.content_hash == items[key].content_hash


async def test_a_project_without_a_name_is_an_error(azure: FakeAzure) -> None:
    azure.projects[P1] = {"visibility": "public"}
    with pytest.raises(ConnectorContentError, match="project without its fields"):
        await full_pass(azure.adapter())


# -- several projects and settings --------------------------------------------------------------------


async def test_projects_follow_each_other(azure: FakeAzure) -> None:
    azure.projects[P2] = {"name": "Two", "visibility": "private"}
    azure.item(9, project=P2)
    config = credential(projects=[f"acme/{P2}", KEY], include_wikis=False, include_files=False)
    items, cursor = await full_pass(azure.adapter(), config, page_size=1)
    assert set(items) == {ticket(1), ticket(2), ticket(9, P2)}
    assert set(cursor["projects"]) == {KEY, f"acme/{P2}"}
    assert not any("/git/" in path or "/wiki/" in path for path in azure.paths())


async def test_without_work_items_none_are_asked_for(azure: FakeAzure) -> None:
    config = credential(include_work_items=False)
    assert set((await full_pass(azure.adapter(), config))[0]) == {README, HOME}
    assert not any("/wit/" in path for path in azure.paths())


async def test_without_wikis_none_are_asked_for(azure: FakeAzure) -> None:
    items, _ = await full_pass(azure.adapter(), credential(include_wikis=False))
    assert set(items) == {README, ticket(1), ticket(2)}
    assert not any("/wiki/" in path for path in azure.paths())


async def test_a_wiki_page_of_a_repository_is_read_once(azure: FakeAzure) -> None:
    azure.wikis.clear()
    azure.commit(R1, {"/README.md": "Hello", "/docs/Start.md": "Go", "/docs/a.txt": "Text"})
    azure.wiki(R1, "/docs", "main")
    items, _ = await full_pass(azure.adapter(), credential(include_work_items=False))
    assert set(items) == {
        README,
        f"file:{KEY}:{R1}:/docs/a.txt",
        f"page:{KEY}:{W1}:/docs/Start.md",
    }


async def test_other_settings_start_again(azure: FakeAzure) -> None:
    adapter = azure.adapter()
    _, cursor = await full_pass(adapter)
    config = credential(history_months=24)
    assert (await delta(adapter, cursor, config))[0] is None
    page = await adapter.list_items(**arguments(credential(), {}, 1))
    with pytest.raises(ConnectorContentError, match="next sync starts again"):
        await adapter.list_items(**arguments(config, page.next_cursor or {}, 1))


# -- repositories ------------------------------------------------------------------------------------


@pytest.mark.parametrize("change", ["gone", "branch", "disabled", "history"])
async def test_what_a_delta_cannot_follow_needs_a_full_pass(azure: FakeAzure, change: str) -> None:
    adapter = azure.adapter()
    _, cursor = await full_pass(adapter)
    azure.now += timedelta(hours=1)
    if change == "gone":
        azure.repos.clear()
    elif change == "branch":
        azure.repos[P1][0]["defaultBranch"] = "refs/heads/next"
    elif change == "disabled":
        azure.repos[P1][0]["isDisabled"] = True
    else:
        cursor["projects"][KEY]["git"][f"repo:{R1}"]["commit"] = "0" * 40
    assert (await delta(azure.adapter(), cursor))[0] is None


async def test_a_repository_that_disappears_while_it_is_read(azure: FakeAzure) -> None:
    azure.commit(R1, {f"/{n}.md": "x" for n in range(4)})
    page = await azure.adapter().list_items(**arguments(credential(), {}, 2))
    azure.repos.clear()
    with pytest.raises(ConnectorContentError, match="changed during the sync"):
        await azure.adapter().list_items(**arguments(credential(), page.next_cursor or {}, 2))


async def test_a_push_during_a_page_break_does_not_mix_commits(azure: FakeAzure) -> None:
    azure.commit(R1, {f"/{n}.md": "x" for n in range(4)})
    adapter = azure.adapter()
    page = await adapter.list_items(**arguments(credential(), {}, 2))
    azure.commit(R1, {"/3.md": "x"})
    cursor, found = page.next_cursor or {}, {item.title for item in page.items}
    while page.has_more:
        page = await azure.adapter().list_items(**arguments(credential(), cursor, 2))
        cursor = page.next_cursor or cursor
        found |= {item.title for item in page.items}
    assert {f"Code/{n}.md" for n in range(4)} <= found
    changes, _ = await delta(adapter, cursor)
    assert changes == {f"file:{KEY}:{R1}:/{n}.md": None for n in range(3)}


async def test_a_new_name_sends_the_files_again(azure: FakeAzure) -> None:
    adapter = azure.adapter()
    _, cursor = await full_pass(adapter)
    azure.now += timedelta(hours=1)
    azure.repos[P1][0]["name"] = "Renamed"
    changes, _ = await delta(adapter, cursor)
    assert changes is not None and set(changes) == {README}
    item = changes[README]
    assert item is not None and item.title == "Renamed/README.md"


async def test_a_new_repository_and_an_empty_one(azure: FakeAzure) -> None:
    adapter = azure.adapter()
    _, cursor = await full_pass(adapter)
    azure.now += timedelta(hours=1)
    azure.repo(R2, "Second")
    azure.repos[P1].append({"id": P2, "name": "Empty"})
    changes, cursor = await delta(adapter, cursor)
    assert changes is not None and set(changes) == {f"file:{KEY}:{R2}:/README.md"}
    assert cursor["projects"][KEY]["git"][f"repo:{P2}"]["commit"] is None


# -- pull requests -------------------------------------------------------------------------------------


async def test_pull_requests(azure: FakeAzure) -> None:
    def pull(number: int) -> str:
        return f"pull:{KEY}:{R1}:{number}"

    azure.pull(1)
    azure.pull(2, status="completed", closedDate=START)
    azure.pull(3, creationDate=OLD)
    adapter, config = azure.adapter(), credential(include_files=False, **PULLS)
    items, cursor = await full_pass(adapter, config, page_size=1)
    assert {key for key in items if key.startswith("pull:")} == {pull(1), pull(2)}
    assert README not in items
    azure.now += timedelta(hours=1)
    azure.pull(1, status="completed", closedDate=later(20))
    azure.pull(4)
    changes, _ = await delta(adapter, cursor, config)
    # An open one is read every time; a closed one only after it was closed.
    assert changes is not None and set(changes) == {pull(1), pull(4)}
    closed = changes[pull(1)]
    assert closed is not None and closed.metadata["state"] == "completed"


# -- load ------------------------------------------------------------------------------------------------


async def test_a_page_ends_when_the_service_asks_to_slow_down(azure: FakeAzure) -> None:
    """Retry-After on a good answer: what was read is kept, and the next page waits."""
    answers = iter([{"Retry-After": "40"}])

    def slow(request: httpx.Request) -> httpx.Response:
        body = {"comments": azure.comments.get(1, [])}
        return httpx.Response(200, json=body, headers=next(answers, {}))

    azure.comments[1] = [comment(1, "One")]
    azure.item(1)
    azure.overrides["/1/comments"] = slow
    adapter, config = azure.adapter(), credential(include_wikis=False, include_files=False)
    page = await adapter.list_items(**arguments(config, {}, 10))
    assert [item.provider_item_id for item in page.items] == [ticket(1)]
    with pytest.raises(ConnectorRateLimitError) as raised:
        await adapter.list_items(**arguments(config, page.next_cursor or {}, 10))
    assert 38 <= (raised.value.retry_after_seconds or 0) <= 40
    # Another connection does not wait, and another worker goes on with the next item.
    assert await adapter.list_items(**arguments({**config, "connection_scope": "other"}, {}, 10))
    page = await azure.adapter().list_items(**arguments(config, page.next_cursor or {}, 10))
    assert [item.provider_item_id for item in page.items] == [ticket(2)]


async def test_pull_requests_go_on_behind_the_last_one_after_a_pause(azure: FakeAzure) -> None:
    for number in (1, 2, 3):
        azure.pull(number)
    azure.answer("/2/threads", 200, {"value": []}, Retry_After="40")
    config = credential(include_wikis=False, include_files=False, include_work_items=False, **PULLS)
    page = await azure.adapter().list_items(**arguments(config, {}, 10))
    assert [item.metadata["number"] for item in page.items] == [3, 2]
    page = await azure.adapter().list_items(**arguments(config, page.next_cursor or {}, 10))
    assert [item.metadata["number"] for item in page.items] == [1]


async def test_no_page_makes_more_than_thirty_calls(azure: FakeAzure) -> None:
    azure.wikis[P1] = []
    for number in range(1, 41):
        azure.comments[number] = [comment(1, "One")]
        azure.item(number)
        azure.pull(number, description="x" * 400)
    adapter, config, cursor = azure.adapter(), credential(**PULLS), {}
    items: set[str] = set()
    while True:
        azure.requests.clear()
        page = await adapter.list_items(**arguments(config, cursor, 100))
        assert len(azure.requests) <= 30
        if not page.has_more:
            break
        items |= {item.provider_item_id for item in page.items}
        cursor = page.next_cursor or {}
    assert len(items) == 81


async def test_many_quiet_projects_share_pages(azure: FakeAzure) -> None:
    keys = [f"{n:08d}-0000-0000-0000-000000000000" for n in range(12)]
    azure.projects = {key: {"name": key, "visibility": "private"} for key in keys}
    config = credential(projects=[f"acme/{key}" for key in keys])
    items, cursor = await full_pass(azure.adapter(), config)
    assert items == {} and len(cursor["projects"]) == 12


async def test_a_failed_page_leaves_the_cursor_alone(azure: FakeAzure) -> None:
    """The engine asks again with the same cursor, so a half finished page may not change it."""
    adapter, config = azure.adapter(), credential(include_files=False)
    page = await adapter.list_items(**arguments(config, {}, 1))
    assert [item.provider_item_id for item in page.items] == [HOME]
    sent = arguments(config, page.next_cursor or {}, 1)
    before = repr(sent["cursor"])
    azure.answer("/wiql", 500)
    with pytest.raises(ConnectorProviderUnavailableError):
        await adapter.list_items(**sent)
    assert repr(sent["cursor"]) == before
    del azure.overrides["/wiql"]
    page = await adapter.list_items(**sent)
    assert [item.provider_item_id for item in page.items] == [ticket(1)]
