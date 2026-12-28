"""Stack Overflow Internal: full pass, changes, access and the downloaded text."""

from __future__ import annotations

from typing import Any

import pytest

from app.domains.connectors.providers.stack_overflow import walker
from app.domains.connectors.providers.stack_overflow.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.stack_overflow.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    MissingItem,
    default_sync_adapter_registry,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from tests.connector_contract import setup_problems, shared_state
from tests.test_connector_stack_overflow_support import (
    CONNECTION,
    ORG,
    FakeStack,
    answer,
    arguments,
    credential,
    delta,
    full,
    post,
    text_of,
)

ALL = {"question:1", "question:2", "question:3", "article:5", "collection:7"}


@pytest.fixture
def stack() -> FakeStack:
    return FakeStack()


def test_registration() -> None:
    assert default_provider_registry.require(PROVIDER_KEY) == REGISTRATION
    assert default_sync_adapter_registry.require(PROVIDER_KEY) is ADAPTER
    assert setup_problems(REGISTRATION, ADAPTER) == []
    assert shared_state(PROVIDER_KEY) == []


async def test_contract_suite(stack: FakeStack) -> None:
    await run_adapter_contract_suite(
        stack.adapter(), organization_id=ORG, connection_id=CONNECTION, credential=credential()
    )


async def test_full_pass_reads_everything_for_the_team(stack: FakeStack) -> None:
    adapter, given = stack.adapter(), credential()

    items, cursor = await full(adapter, given, size=2)

    assert set(items) == ALL
    assert cursor["phase"] == "done"
    assert set(cursor["known"]) == ALL
    readers = items["question:1"].access.readers
    assert all(item.access.mode is ItemAccessMode.restricted for item in items.values())
    assert [reader.kind.value for reader in readers] == ["group"]
    assert all(item.access.readers == readers for item in items.values())
    assert items["question:1"].source_url == "https://stackoverflowteams.com/c/acme/questions/1"
    assert str(items["question:1"].organization_id) == ORG
    assert str(items["question:1"].connection_id) == CONNECTION
    assert {request.method for request in stack.requests} == {"GET"}
    assert {request.url.host for request in stack.requests} == {"api.stackoverflowteams.com"}


async def test_question_text(stack: FakeStack) -> None:
    stack.questions[0].update(commentCount=1, isClosed=True, isObsolete=True)
    stack.questions[0]["body"] = (
        "<p>How?</p><em>Why</em><pre>if x:\n    go()</pre><script>x()</script>"
    )
    stack.questions[0]["body"] += "<table><tr><td>a</td><td>b</td></tr></table></pre>"
    stack.answers[1] = [
        answer(11, "Later and wrong", creationDate="2026-01-03T00:00:00Z"),
        answer(12, "The accepted one", isAccepted=True, score=9, commentCount=1),
        answer(13, "Removed", isDeleted=True),
    ]
    stack.comments["questions/1"] = [
        {"id": 2, "body": "Why though", "ownerDisplayName": "Gino"},
        {"id": 3, "body": "  "},
    ]
    stack.comments["questions/1/answers/12"] = [
        {"id": 4, "body": "Thanks", "creationDate": "2026-01-04T00:00:00Z"}
    ]
    adapter, given = stack.adapter(), credential()
    items, _ = await full(adapter, given)

    text = await text_of(adapter, items["question:1"], given)

    assert text.startswith("First\n\nType: Question\nTags: ops\nScore: 2\nAsked by: Vera\n")
    assert "Status: Closed, Obsolete\nAccepted answer: Yes" in text
    assert "if x:\n    go()" in text
    assert "x()" not in text
    assert "Removed" not in text
    assert "- Gino: Why though" in text
    assert "a b" in text
    assert "Accepted answer by Olga (2026-01-03), score 9:\nThe accepted one" in text
    assert "Comments on this answer:\n- Unknown user (2026-01-04): Thanks" in text
    assert text.index("The accepted one") < text.index("Later and wrong")


async def test_article_and_collection_text(stack: FakeStack) -> None:
    stack.articles[0].update(commentCount=1, owner=None, title="")
    stack.comments["articles/5"] = [{"id": 1, "body": "Noted"}]
    adapter, given = stack.adapter(), credential()
    items, _ = await full(adapter, given)

    article = await text_of(adapter, items["article:5"], given)
    shelf = await text_of(adapter, items["collection:7"], given)

    assert article.startswith("Article 5\n\nType: Policy")
    assert "Written by: Unknown user" in article
    assert "Comments:\n- Unknown user: Noted" in article
    assert "For newcomers\n\nContents:\n- Article: Guide\n- Question: Q" in shelf


async def test_download_reads_again_without_memory(stack: FakeStack) -> None:
    given = credential()
    items, _ = await full(stack.adapter(), given)

    for item in items.values():
        # Another worker: nothing remembered.
        assert (await text_of(stack.adapter(), item, given)).startswith(item.title)


async def test_memory_is_per_connection(stack: FakeStack) -> None:
    adapter = stack.adapter()
    items, _ = await full(adapter, credential(scope="one"))
    stack.requests.clear()

    await text_of(adapter, items["question:1"], credential(scope="two"))

    assert stack.requests


async def test_download_refuses(stack: FakeStack) -> None:
    adapter = stack.adapter()

    async def get(item_id: str, **extra: Any) -> Any:
        return await adapter.download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=credential(**extra)
        )

    stack.articles[0]["state"] = "draft"
    stack.questions[0]["isDeleted"] = True
    assert await get("article:5") is None
    assert await get("question:1") is None
    assert await get("user:1") is None
    assert await get("question:x") is None
    assert await get("article:5", include_articles=False) is None
    with pytest.raises(ConnectorContentError):
        await get("question:99")
    stack.collections[0]["isDeleted"] = False
    del stack.collections[0]["content"]
    with pytest.raises(ConnectorContentError):
        await get("collection:7")


async def test_repeat_without_changes(stack: FakeStack) -> None:
    given = credential()
    first, cursor = await full(stack.adapter(), given)
    second, _ = await full(stack.adapter(), given)
    changed, removed, following, again = await delta(stack.adapter(), given, cursor)

    assert {k: v.content_hash for k, v in first.items()} == {
        k: v.content_hash for k, v in second.items()
    }
    assert (changed, removed, again) == ({}, [], False)
    assert following["known"] == cursor["known"]


async def test_a_call_asks_for_a_limited_number_of_pages(
    stack: FakeStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    given = credential()
    _, cursor = await full(stack.adapter(), given)
    monkeypatch.setattr(walker, "MAX_REQUESTS", 1)

    page = await stack.adapter().delta_sync(**arguments(given, cursor))

    assert page.items == []
    assert page.has_more
    assert page.next_cursor is not None
    assert page.next_cursor["page"] == 2


async def test_changes_and_deletions(stack: FakeStack) -> None:
    adapter, given = stack.adapter(), credential()
    first, cursor = await full(adapter, given)
    stack.answers[1].append(answer(12, "New answer"))
    stack.questions[0]["lastActivityDate"] = "2026-02-01T00:00:00Z"
    stack.questions.append(post(4, "Fourth"))
    del stack.questions[1]
    stack.collections[0]["description"] = "Changed"

    changed, removed, following, again = await delta(adapter, given, cursor, size=1)

    assert set(changed) == {"question:1", "question:4", "collection:7"}
    assert removed == ["question:2"]
    assert not again
    assert changed["question:1"].content_hash != first["question:1"].content_hash
    assert "question:2" not in following["known"]
    assert "New answer" in await text_of(adapter, changed["question:1"], given)


async def test_item_missed_by_a_list_is_not_removed(stack: FakeStack) -> None:
    adapter, given = stack.adapter(), credential()
    _, cursor = await full(adapter, given)
    stack.faults["/questions"] = (200, {}, {"items": stack.questions[:1], "totalPages": 1})

    changed, removed, following, _ = await delta(adapter, given, cursor)

    assert (changed, removed) == ({}, [])
    assert following["known"]["question:2"] == ""
    stack.faults.clear()
    changed, _, _, _ = await delta(adapter, given, following)
    assert set(changed) == {"question:2", "question:3"}


async def test_item_refused_by_id_is_kept(stack: FakeStack) -> None:
    adapter, given = stack.adapter(), credential()
    _, cursor = await full(adapter, given)
    del stack.questions[1]
    stack.faults["/questions/2"] = (403, {}, {})

    _, removed, following, _ = await delta(adapter, given, cursor)

    assert removed == []
    assert "question:2" in following["known"]


async def test_kind_switched_off_is_removed(stack: FakeStack) -> None:
    given = credential()
    _, cursor = await full(stack.adapter(), given)
    off = credential(include_articles=False, include_collections=False)

    _, removed, _, _ = await delta(stack.adapter(), off, cursor)

    assert removed == ["article:5", "collection:7"]


async def test_many_missing_asks_for_a_full_pass(stack: FakeStack) -> None:
    stack.page_size = 100
    stack.questions = [post(number, f"Q{number}") for number in range(1, 31)]
    given = credential()
    _, cursor = await full(stack.adapter(), given, size=100)
    stack.questions = []

    changed, removed, _, again = await delta(stack.adapter(), given, cursor)

    assert (changed, removed, again) == ({}, [], True)


async def test_unreadable_item_is_kept_and_tried_again(stack: FakeStack) -> None:
    stack.faults["/questions/1/answers"] = (404, {}, {})
    stack.faults["/collections/7"] = (404, {}, {})
    adapter, given = stack.adapter(), credential()

    items, cursor = await full(adapter, given)

    assert set(items) == ALL
    assert cursor["known"]["question:1"] == ""
    with pytest.raises(ConnectorContentError):
        await text_of(adapter, items["question:1"], given)
    stack.faults.clear()
    changed, _, _, _ = await delta(adapter, given, cursor)
    assert set(changed) == {"question:1", "collection:7"}


@pytest.mark.parametrize("status", [400, 403])
async def test_one_refused_question_does_not_stop_the_others(stack: FakeStack, status: int) -> None:
    stack.faults["/questions/1/answers"] = (status, {}, {})
    adapter, given = stack.adapter(), credential()

    items, cursor = await full(adapter, given)

    assert set(items) == ALL
    assert cursor["known"]["question:1"] == ""
    with pytest.raises(ConnectorContentError):
        await text_of(adapter, items["question:1"], given)


async def test_a_call_ends_after_many_requests(
    stack: FakeStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ten questions with hundreds of comments would not fit into the time of one call."""
    monkeypatch.setattr(walker, "MAX_REQUESTS_WITH_READS", 6)
    stack.page_size = 100
    stack.answers = {
        number: [answer(number * 10 + n, "Yes", commentCount=1) for n in range(5)]
        for number in (1, 2, 3)
    }
    adapter, given = stack.adapter(), credential()
    cursor: dict[str, Any] = {}
    seen: list[int] = []
    found: set[str] = set()
    for _ in range(20):
        stack.requests.clear()
        page = await adapter.list_items(**arguments(given, cursor))
        seen.append(len(stack.requests))
        found |= {item.provider_item_id for item in page.items}
        if not page.has_more:
            break
        cursor = page.next_cursor or {}
    assert found == ALL
    assert max(seen) <= 6 + 6


async def test_another_team_in_the_middle_of_a_pass(stack: FakeStack) -> None:
    """The numbers of the first team must not hide the items of the second one."""
    first = await stack.adapter().list_items(**arguments(credential(), {}, 1))
    other = credential("https://acme.stackenterprise.co")

    page = await stack.adapter().list_items(**arguments(other, first.next_cursor or {}, 1))

    assert [item.provider_item_id for item in page.items] == ["question:1"]
    assert (
        await stack.adapter().delta_sync(**arguments(other, first.next_cursor or {}))
    ).full_pass_needed


async def test_a_text_of_another_team_opens_for_nobody(stack: FakeStack) -> None:
    items, _ = await full(stack.adapter(), credential())
    item = items["question:1"]
    downloads = [
        await stack.adapter().download_file_content(
            provider_item_id="question:1",
            mime_type=None,
            decrypted_credential=given,
            metadata=item.metadata,
        )
        for given in (credential(), credential("https://acme.stackenterprise.co"))
    ]

    same, foreign = (item.access.narrowed_by(d.access) for d in downloads)

    assert same.digest() == item.access.digest()
    assert not foreign.readers


async def test_find_gone(stack: FakeStack) -> None:
    stack.articles[0]["state"] = "draft"
    stack.faults["/questions/2"] = (403, {}, {})
    ids = ["question:1", "question:2", "question:9", "article:5", "comment:1"]

    gone = await stack.adapter().find_gone(
        items=[MissingItem(value, "thread", None) for value in ids],
        provider_source_id=None,
        decrypted_credential=credential(),
    )

    assert gone == {"question:9", "article:5", "comment:1"}


async def test_group_members(stack: FakeStack) -> None:
    adapter, given = stack.adapter(), credential()
    items, _ = await full(adapter, given)
    group = items["question:1"].access.readers[0].provider_id

    found = await adapter.fetch_group_members(
        group_ids=[group, "members:other"], decrypted_credential=given
    )

    by_id = {entry.group_id: entry.members for entry in found}
    assert by_id["members:other"] == ()
    assert [(m.provider_id, m.email) for m in by_id[group]] == [
        ("1", "admin@example.test"),
        ("2", "vera@example.test"),
        ("3", None),
    ]
    stack.users = stack.users[:1]
    found = await adapter.fetch_group_members(group_ids=[group], decrypted_credential=given)
    assert [m.provider_id for m in found[0].members] == ["1"]
    assert await adapter.fetch_group_members(group_ids=[], decrypted_credential=given) == []


async def test_group_that_cannot_be_read_is_left_out(stack: FakeStack) -> None:
    adapter, given = stack.adapter(), credential()
    items, _ = await full(adapter, given)
    group = items["question:1"].access.readers[0].provider_id
    stack.users = [{"id": 1, "email": "admin@example.test"}, {"id": 2}]

    assert await adapter.fetch_group_members(group_ids=[group], decrypted_credential=given) == []


async def test_another_team_has_another_group(stack: FakeStack) -> None:
    adapter = stack.adapter()
    items, _ = await full(adapter, credential())
    group = items["question:1"].access.readers[0].provider_id
    other = credential("https://acme.stackenterprise.co")

    found = await adapter.fetch_group_members(group_ids=[group], decrypted_credential=other)

    assert [entry.members for entry in found] == [()]


async def test_token_of_an_ordinary_member_is_refused(stack: FakeStack) -> None:
    stack.users = [{"id": 1}, {"id": 2}]

    with pytest.raises(ConnectorPermissionError, match="administrator"):
        await full(stack.adapter(), credential())


async def test_delta_without_a_cursor_and_a_done_cursor(stack: FakeStack) -> None:
    adapter = stack.adapter()

    empty = await adapter.delta_sync(**arguments(credential(), {}))
    done = await adapter.list_items(**arguments(credential(), {"phase": "done"}))

    assert empty.full_pass_needed
    assert done.items == []
    assert not done.has_more
    assert stack.requests == []


async def test_cursor_of_another_team_asks_for_a_full_pass(stack: FakeStack) -> None:
    _, cursor = await full(stack.adapter(), credential())
    other = credential("https://acme.stackenterprise.co")

    page = await stack.adapter().delta_sync(**arguments(other, cursor))

    assert page.full_pass_needed
    assert page.items == []


async def test_sources_are_refused(stack: FakeStack) -> None:
    given = {**arguments(credential(), {}), "provider_source_id": "x"}

    with pytest.raises(ConnectorPermissionError):
        await stack.adapter().list_items(**given)
