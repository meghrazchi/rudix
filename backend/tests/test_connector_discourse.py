"""Discourse: what is read, who may read it, and what changes between syncs.

The forum is the simulated service of ``tests/connector_simulation``, answering through
``httpx.MockTransport``.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.discourse import walker
from app.domains.connectors.providers.discourse.adapter import DiscourseConnectorAdapter
from app.domains.connectors.providers.discourse.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.discourse.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    DeltaItem,
    MissingItem,
    default_sync_adapter_registry,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from tests.connector_contract import setup_problems, shared_state
from tests.connector_simulation.providers.discourse import Discourse
from tests.connector_simulation.wire import Answer, Call

ORG, CONNECTION = str(uuid4()), str(uuid4())


class Forum:
    """The simulated forum behind a transport; ``faults`` answers a path instead of it."""

    def __init__(self) -> None:
        self.service = Discourse("alpha")
        self.calls: list[Call] = []
        self.faults: dict[str, Answer] = {}
        self.adapter = DiscourseConnectorAdapter(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> Answer:
        request.read()
        call = Call.of(request)
        self.calls.append(call)
        if call.path in self.faults and "api-key" in call.headers:
            return self.faults[call.path]
        if not self.service.is_signed_in(call):
            return self.service.unauthorized()
        return self.service.answer(call)

    def paths(self) -> list[str]:
        return [call.path for call in self.calls]

    def credential(self, **more: Any) -> dict[str, Any]:
        return {
            "service_account_json": self.service.key_fields(),
            "category_ids": ["5", "6"],
            "connection_scope": CONNECTION,
            **more,
        }

    def args(self, cursor: dict, **more: Any) -> dict[str, Any]:
        return {
            "organization_id": ORG,
            "connection_id": CONNECTION,
            "external_source_id": None,
            "provider_source_id": None,
            "decrypted_credential": self.credential(**more),
            "cursor": cursor,
            "page_size": 10,
        }

    async def full(self, **more: Any) -> tuple[dict[str, NormalizedExternalItem], dict]:
        items: dict[str, NormalizedExternalItem] = {}
        cursor: dict = {}
        for _ in range(100):
            page = await self.adapter.list_items(**self.args(cursor, **more))
            items.update({item.provider_item_id: item for item in page.items})
            if not page.has_more:
                return items, cursor
            cursor = page.next_cursor or {}
        raise AssertionError("the full pass does not end")

    async def delta(self, cursor: dict, **more: Any) -> tuple[list[DeltaItem], dict, bool]:
        changes: list[DeltaItem] = []
        for _ in range(100):
            page = await self.adapter.delta_sync(**self.args(cursor, **more))
            changes += page.items
            cursor = page.next_cursor or cursor
            if not page.has_more:
                return changes, cursor, page.full_pass_needed
        raise AssertionError("the delta does not end")

    async def download(self, item: NormalizedExternalItem, **more: Any) -> Any:
        return await self.adapter.download_file_content(
            provider_item_id=item.provider_item_id,
            mime_type=item.mime_type,
            decrypted_credential=self.credential(**more),
            metadata=item.metadata,
        )


@pytest.fixture
def forum() -> Forum:
    return Forum()


def test_registration_and_plugin() -> None:
    assert default_provider_registry.require(PROVIDER_KEY) == REGISTRATION
    assert default_sync_adapter_registry.require(PROVIDER_KEY) is ADAPTER
    assert setup_problems(REGISTRATION, ADAPTER) == []
    assert shared_state(PROVIDER_KEY) == []


async def test_contract_suite(forum: Forum) -> None:
    await run_adapter_contract_suite(
        forum.adapter, organization_id=ORG, connection_id=CONNECTION, credential=forum.credential()
    )


async def test_full_pass_reads_topics_and_their_readers(forum: Forum) -> None:
    service = forum.service
    items, _ = await forum.full()
    assert set(items) == set(service.expected)
    first, inside = items[service.first], items[service.inside]
    assert first.access is not None and first.access.mode is ItemAccessMode.public_in_source
    assert inside.access is not None
    site = service.first.partition(":")[0]
    assert [r.provider_id for r in inside.access.readers] == [
        f"group:{site}:3",
        f"group:{site}:41",
    ]
    assert first.source_url == f"https://{service.host}/t/a-topic/100"
    assert first.organization_id is not None and str(first.organization_id) == ORG
    content, name, mime = await forum.download(first)
    text = content.decode()
    assert (name, mime) == ("How to deploy alpha.txt", "text/plain")
    assert "Which command alpha" in text and "Category: General" in text
    for secret in ("whisper", "flagged and hidden", "withdrawn"):
        assert secret not in text
    # Only the chosen categories were listed.
    listed = {c.query["category"] for c in forum.calls if c.path == "/latest.json"}
    assert listed == {"5", "6"}


async def test_the_key_goes_only_with_signed_requests(forum: Forum) -> None:
    await forum.full()
    visitors = [c for c in forum.calls if "api-key" not in c.headers]
    assert [c.path for c in visitors] == ["/c/5/show.json"] * len(visitors) and visitors
    assert all("cookie" not in c.headers for c in forum.calls)
    assert {c.request.url.host for c in forum.calls} == {forum.service.host}


async def test_login_required_is_never_public(forum: Forum) -> None:
    handle = forum.service.answer

    def login_required(call: Call) -> Answer:
        return handle(call) if "api-key" in call.headers else Answer(403, json={})

    forum.service.answer = login_required  # type: ignore[method-assign]
    items, _ = await forum.full()
    access = items[forum.service.first].access
    assert access is not None and access.mode is ItemAccessMode.restricted
    assert access.readers[0].provider_id.startswith("members:")


async def test_quiet_delta_reads_no_topic(forum: Forum) -> None:
    _, cursor = await forum.full()
    forum.calls.clear()
    changes, again, _ = await forum.delta(cursor)
    assert changes == []
    assert not [p for p in forum.paths() if p.startswith("/t/")]
    assert again["known"] == cursor["known"]


async def test_changes_new_edit_and_delete(forum: Forum) -> None:
    service = forum.service
    items, cursor = await forum.full()
    service.edit()
    service.delete()
    added = service.add_item("New topic", "fresh")
    changes, cursor, _ = await forum.delta(cursor)
    by_id = {change.provider_item_id: change for change in changes}
    assert by_id[service.second].is_deleted
    assert set(by_id) == {service.first, service.second, added}
    edited = by_id[service.first].item
    assert edited is not None and edited.content_hash != items[service.first].content_hash
    assert service.second not in cursor["known"]


async def test_an_edit_the_lists_do_not_show_arrives_with_the_full_pass(forum: Forum) -> None:
    service = forum.service
    items, cursor = await forum.full()
    service.topics[100]["posts"][1]["hidden"] = True
    changes, _, _ = await forum.delta(cursor)
    assert changes == []
    again, _ = await forum.full()
    assert again[service.first].content_hash != items[service.first].content_hash


async def test_new_readers_are_reported_without_reading(forum: Forum) -> None:
    service = forum.service
    items, cursor = await forum.full()
    service.categories[6]["group_permissions"] = []
    forum.calls.clear()
    changes, _, _ = await forum.delta(cursor)
    [change] = changes
    assert change.item is not None and change.item.access is not None
    assert change.item.access.readers == ()
    assert change.item.content_hash == items[service.inside].content_hash
    assert not [p for p in forum.paths() if p.startswith("/t/")]


async def test_many_missing_topics_ask_for_a_full_pass(forum: Forum) -> None:
    _, cursor = await forum.full()
    site = forum.service.first.partition(":")[0]
    cursor["known"].update({f"{site}:{n}": "a|b|c" for n in range(1000, 1030)})
    changes, _, full_pass = await forum.delta(cursor)
    assert full_pass and not any(change.is_deleted for change in changes)


async def test_another_forum_or_no_cursor_needs_a_full_pass(forum: Forum) -> None:
    for cursor in ({}, {"known": {}, "site": "other"}):
        page = await forum.adapter.delta_sync(**forum.args(cursor))
        assert page.full_pass_needed and not page.items
    assert forum.calls == []
    done = await forum.adapter.list_items(**forum.args({"phase": "done"}))
    assert done.items == [] and not done.has_more


async def test_a_refused_category_is_left_out_and_nothing_is_removed(forum: Forum) -> None:
    _, cursor = await forum.full()
    forum.faults["/c/6/show.json"] = Answer(403, json={})
    changes, cursor, _ = await forum.delta(cursor)
    assert changes == []
    kept = cursor["known"][forum.service.inside]
    assert kept.startswith("|"), "it is read again next time"
    items, _ = await forum.full()
    assert forum.service.inside not in items


@pytest.mark.parametrize(
    "answer",
    [Answer(404, json={}), Answer(200, json={"category": {"id": 99}})],
)
async def test_nothing_readable_ends_the_run(forum: Forum, answer: Answer) -> None:
    forum.faults["/c/5/show.json"] = answer
    forum.faults["/c/6/show.json"] = answer
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        await forum.full()


async def test_a_refused_list_is_like_a_refused_category(forum: Forum) -> None:
    forum.faults["/latest.json"] = Answer(403, json={})
    with pytest.raises(ConnectorPermissionError):
        await forum.full()


async def test_a_key_that_hides_groups_is_refused(forum: Forum) -> None:
    forum.faults["/c/5/show.json"] = Answer(200, json={"category": {"id": 5}})
    with pytest.raises(ConnectorPermissionError, match="who may read"):
        await forum.full()


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (Answer(403, json={}), ConnectorAuthError),
        (Answer(404), ConnectorAuthError),
        (Answer(401, json={}), ConnectorAuthError),
        (Answer(200, json={"current_user": {"admin": False}}), ConnectorPermissionError),
        (Answer(200, json={}), ConnectorPermissionError),
        (Answer(503), ConnectorProviderUnavailableError),
    ],
)
async def test_the_key_is_checked_first(
    forum: Forum, answer: Answer, error: type[Exception]
) -> None:
    forum.faults["/session/current.json"] = answer
    with pytest.raises(error):
        await forum.full()
    assert forum.paths() == ["/session/current.json"]


@pytest.mark.parametrize(
    "answer",
    [
        Answer(200, json={}),
        Answer(200, json={"topic_list": {"topics": [{"title": "no id"}]}}),
    ],
)
async def test_a_broken_list_is_not_an_empty_one(forum: Forum, answer: Answer) -> None:
    forum.faults["/latest.json"] = answer
    with pytest.raises(ConnectorProviderUnavailableError, match="list of topics"):
        await forum.full()


async def test_pages_that_repeat_or_never_end(
    forum: Forum, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = {"id": 100, "category_id": 5, "visible": True}
    listing = {"topics": [row], "more_topics_url": "/more"}
    forum.faults["/latest.json"] = Answer(200, json={"topic_list": listing})
    with pytest.raises(ConnectorProviderUnavailableError, match="repeats"):
        await forum.full()
    monkeypatch.setattr(walker, "MAX_LIST_PAGES", 0)
    with pytest.raises(ConnectorProviderUnavailableError, match="too many pages"):
        await forum.full()


async def test_too_many_topics(forum: Forum, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(walker, "MAX_ITEMS", 1)
    with pytest.raises(ConnectorProviderUnavailableError, match="more topics"):
        await forum.full()


async def test_a_limit_is_passed_on_with_its_wait(forum: Forum) -> None:
    forum.faults["/t/100.json"] = forum.service.rate_limited(42)
    with pytest.raises(ConnectorRateLimitError) as caught:
        await forum.full()
    assert caught.value.retry_after_seconds == 42


async def test_one_call_stays_under_the_limit_of_a_minute(forum: Forum) -> None:
    for number in range(20):
        item = forum.service.add_item(f"Long {number}", "start")
        for part in range(200):
            forum.service._reply(item, f"part {part}")
    cursor: dict = {}
    while True:
        forum.calls.clear()
        page = await forum.adapter.list_items(**forum.args(cursor))
        assert len(forum.calls) < 60
        if not page.has_more:
            break
        cursor = page.next_cursor or {}


async def test_an_unreadable_topic_keeps_its_text_and_gets_new_readers(forum: Forum) -> None:
    service = forum.service
    items, cursor = await forum.full()
    service.categories[6]["group_permissions"] = []
    service.rename()
    service.move()
    service.topics[101]["title"] = "changed"
    forum.faults["/t/101.json"] = Answer(422, json={})
    service.broken.add(102)
    service.topics[102]["title"] = "changed too"
    changes, cursor, _ = await forum.delta(cursor)
    kept = {change.provider_item_id: change.item for change in changes}[service.second]
    assert kept is not None and kept.content_hash == items[service.second].content_hash
    assert cursor["known"][service.second].startswith("|")
    # A new topic that cannot be read is left out until it can.
    broken = service._topic(5, "Never read", "x")
    forum.faults[f"/t/{broken.partition(':')[2]}.json"] = Answer(403, json={})
    fresh, _ = await forum.full()
    assert broken not in fresh and service.second not in fresh


async def test_download_reads_again_with_todays_readers(forum: Forum) -> None:
    service = forum.service
    items, _ = await forum.full()
    item = items[service.first]
    forum.adapter._texts._entries.clear()
    service.categories[5].update(read_restricted=True, group_permissions=[])
    download = await forum.download(item)
    assert download.access.readers == ()
    assert "Which command" in download[0].decode()


async def test_a_remembered_text_must_be_the_listed_one(forum: Forum) -> None:
    items, _ = await forum.full()
    item = items[forum.service.first]
    item.metadata["text_hash"] = "other"
    forum.calls.clear()
    await forum.download(item)
    assert "/t/100.json" in forum.paths()


@pytest.mark.parametrize(
    "change",
    [
        {"visible": False},
        {"category_id": 7},
        {"archetype": "private_message"},
        {"deleted_at": "2026-01-01T00:00:00Z"},
        {"is_shared_draft": True},
        {"posts": []},
    ],
)
async def test_what_left_the_reach_is_not_downloaded_and_is_gone(
    forum: Forum, change: dict[str, Any]
) -> None:
    items, _ = await forum.full()
    item = items[forum.service.first]
    forum.adapter._texts._entries.clear()
    forum.service.topics[100].update(change)
    with pytest.raises(ConnectorContentError):
        await forum.download(item)
    missing = [MissingItem(key, "thread") for key in (item.provider_item_id, forum.service.second)]
    gone = await forum.adapter.find_gone(
        items=missing, provider_source_id=None, decrypted_credential=forum.credential()
    )
    assert gone == {item.provider_item_id}


@pytest.mark.parametrize("path", ["/c/5/show.json", "/t/100.json/never", "/t/100.json"])
async def test_download_of_what_is_refused(forum: Forum, path: str) -> None:
    items, _ = await forum.full()
    forum.adapter._texts._entries.clear()
    if path.endswith("never"):
        forum.service.topics[100]["posts"] = forum.service.topics[100]["posts"][:21]
        for post in forum.service.topics[100]["posts"]:
            post["hidden"] = True
        for _ in range(25):
            forum.service._reply(forum.service.first, "x")
        for post in forum.service.topics[100]["posts"]:
            post["hidden"] = True
    else:
        forum.faults[path] = Answer(403, json={})
    with pytest.raises(ConnectorContentError):
        await forum.download(items[forum.service.first])


async def test_download_of_another_forums_id(forum: Forum) -> None:
    for item_id in ("elsewhere:100", f"{forum.service.first.partition(':')[0]}:x"):
        assert (
            await forum.adapter.download_file_content(
                provider_item_id=item_id, mime_type=None, decrypted_credential=forum.credential()
            )
            is None
        )
    assert forum.calls == []


async def test_find_gone(forum: Forum) -> None:
    service = forum.service
    site = service.first.partition(":")[0]
    del service.topics[101]
    service.broken.add(102)
    # All first posts are hidden, so the later ones decide.
    for item_id in (service.first, service.inside):
        for post in service._raw(item_id)["posts"]:
            post["hidden"] = True
        for number in range(20):
            service._reply(item_id, f"later {number}")
    for post in service._raw(service.inside)["posts"]:
        post["hidden"] = True
    asked = [
        service.first,
        service.second,
        f"{site}:102",
        service.inside,
        "another:100",
        f"{site}:x",
    ]
    gone = await forum.adapter.find_gone(
        items=[MissingItem(key, "thread") for key in asked],
        provider_source_id=None,
        decrypted_credential=forum.credential(),
    )
    assert gone == {service.second, service.inside, "another:100", f"{site}:x"}


async def test_confirming_deletions_takes_several_calls(
    forum: Forum, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, cursor = await forum.full()
    forum.service.delete()
    for number in (100, 102):
        forum.service.topics[number]["visible"] = False
    forum.faults["/t/102.json"] = Answer(403, json={})
    changes, cursor, _ = await forum.delta(cursor)
    removed = {change.provider_item_id for change in changes if change.is_deleted}
    assert removed == {forum.service.first, forum.service.second}
    assert [key for key in cursor["known"] if key.endswith(":102")]
    monkeypatch.setattr("app.domains.connectors.providers.discourse.adapter.MAX_REQUESTS", 0)
    cursor = {**cursor, "phase": "confirm", "missing": ["x:1"], "seen": {}}
    page = await forum.adapter.delta_sync(**forum.args(cursor))
    assert page.next_cursor is not None and page.next_cursor["missing"] == ["x:1"]


async def test_group_members_are_active_people(forum: Forum) -> None:
    service = forum.service
    site = service.first.partition(":")[0]
    service.users[2]["trust_level"] = 3
    service.users[1]["moderator"] = True
    service.users.append({**service._user(7, "staged"), "staged": True})
    service.users.append({**service._user(8, "waiting"), "approved": False})
    service.users.append({**service._user(9, "banned"), "suspended_till": "2999-01-01"})
    service.users.append({**service._user(-1, "system")})
    service.users.append({**service._user(10, "nomail"), "email": None, "trust_level": None})
    names = [f"members:{site}", "members:elsewhere"] + [
        f"group:{site}:{n}" for n in (1, 2, 3, 4, 10, 13, 41, 42, 999)
    ]
    found = await forum.adapter.fetch_group_members(
        group_ids=names, decrypted_credential=forum.credential()
    )
    ids = {
        group.group_id.rpartition(":")[2]: [m.provider_id for m in group.members] for group in found
    }
    everyone = ["1", "2", "3", "4", "10"]
    assert found[0].members[0].email == service.person("admin")
    assert found[0].members[-1].email is None
    assert [m.provider_id for m in found[0].members] == everyone
    assert found[1].members == ()
    assert (ids["1"], ids["2"], ids["3"], ids["4"]) == (["1"], ["2"], ["1", "2"], [])
    assert (ids["10"], ids["13"]) == (everyone, ["3"])
    assert (ids["41"], ids["42"], ids["999"]) == (["3", "4"], ["3"], [])
    assert (
        await forum.adapter.fetch_group_members(
            group_ids=[], decrypted_credential=forum.credential()
        )
        == []
    )


@pytest.mark.parametrize(
    ("path", "answer"),
    [
        ("/groups/by-id/41.json", Answer(403, json={})),
        ("/groups/by-id/41.json", Answer(200, json={"group": {"id": 2}})),
        ("/groups/by-id/41.json", Answer(200, json={"group": {"id": 41, "name": "../x"}})),
        ("/groups/team/members.json", Answer(200, json={"members": []})),
    ],
)
async def test_an_unreadable_group_is_left_out(forum: Forum, path: str, answer: Answer) -> None:
    site = forum.service.first.partition(":")[0]
    forum.faults[path] = answer
    found = await forum.adapter.fetch_group_members(
        group_ids=[f"group:{site}:41"], decrypted_credential=forum.credential()
    )
    assert found == []


async def test_a_group_that_does_not_end(forum: Forum, monkeypatch: pytest.MonkeyPatch) -> None:
    module = "app.domains.connectors.providers.discourse.directory"
    monkeypatch.setattr(f"{module}.MAX_MEMBER_PAGES", 1)
    site = forum.service.first.partition(":")[0]
    rows = {"members": [{"id": 3}], "meta": {"total": 5000}}
    forum.faults["/groups/team/members.json"] = Answer(200, json=rows)
    assert (
        await forum.adapter.fetch_group_members(
            group_ids=[f"group:{site}:41"], decrypted_credential=forum.credential()
        )
        == []
    )


@pytest.mark.parametrize(
    "answer",
    [
        Answer(200, json={"users": []}),
        Answer(200, json=[]),
        Answer(200, json=[{"name": "x"}]),
        Answer(200, json=[{"id": 1}]),  # the same page again and again
    ],
)
async def test_a_broken_user_list(forum: Forum, answer: Answer) -> None:
    forum.faults["/admin/users/list/active.json"] = answer
    with pytest.raises(ConnectorProviderUnavailableError):
        await forum.adapter.fetch_group_members(
            group_ids=["members:x"], decrypted_credential=forum.credential()
        )


async def test_a_limit_does_not_start_the_user_list_again(forum: Forum) -> None:
    forum.service.paging.cap = 2
    handle = forum.service.answer
    limited = [True]

    def once(call: Call) -> Answer:
        if call.query.get("page") == "3" and limited.pop() if limited else False:
            return forum.service.rate_limited(5)
        return handle(call)

    forum.service.answer = once  # type: ignore[method-assign]
    args = {"group_ids": ["members:x"], "decrypted_credential": forum.credential()}
    with pytest.raises(ConnectorRateLimitError):
        await forum.adapter.fetch_group_members(**args)
    forum.calls.clear()
    await forum.adapter.fetch_group_members(**args)
    pages = [c.query["page"] for c in forum.calls if "page" in c.query]
    assert pages[0] == "3"


async def test_categories_to_choose_from(forum: Forum) -> None:
    rows = [
        {"id": 2, "name": "Child", "parent_category_id": 1},
        {"id": 1, "name": "Parent"},
        {"id": 3, "name": ""},
        "junk",
    ]
    forum.faults["/site.json"] = Answer(200, json={"categories": rows})
    credential = forum.credential()
    first = await forum.adapter.discover_sources(decrypted_credential=credential, page_size=2)
    assert [s.name for s in first.sources] == ["Category 3", "Parent"]
    rest = await forum.adapter.discover_sources(
        decrypted_credential=credential, cursor=first.next_cursor, page_size=2
    )
    assert [s.name for s in rest.sources] == ["Parent / Child"] and rest.next_cursor is None
    found = await forum.adapter.discover_sources(decrypted_credential=credential, query="chi")
    assert [s.provider_source_id for s in found.sources] == ["2"]
    forum.faults["/site.json"] = Answer(200, json={})
    with pytest.raises(ConnectorPermissionError, match="no list of categories"):
        await forum.adapter.discover_sources(decrypted_credential=credential)


async def test_a_topic_that_changes_between_list_and_read(forum: Forum) -> None:
    hidden = forum.service.topics[100]
    for post in hidden["posts"]:
        post["hidden"] = True
    moved = {**forum.service.topics[101], "category_id": 7}
    moved.pop("posts")
    forum.faults["/t/101.json"] = Answer(200, json=moved)
    items, _ = await forum.full()
    assert forum.service.first not in items and forum.service.second not in items


async def test_a_page_is_taken_in_shares(forum: Forum) -> None:
    pages = []
    cursor: dict = {}
    while True:
        page = await forum.adapter.list_items(**{**forum.args(cursor), "page_size": 1})
        pages.append(len(page.items))
        if not page.has_more:
            break
        cursor = page.next_cursor or {}
    assert max(pages) == 1 and sum(pages) == len(forum.service.expected)


async def test_a_long_topic_with_only_hidden_posts_is_not_read(forum: Forum) -> None:
    for _ in range(25):
        forum.service._reply(forum.service.first, "x")
    for post in forum.service.topics[100]["posts"]:
        post["hidden"] = True
    items, _ = await forum.full()
    assert forum.service.first not in items
