"""Discourse: who reads what, refusals, and what is read again in its turn."""

from __future__ import annotations

import pytest

from app.domains.connectors.providers.discourse import walker
from app.domains.connectors.providers.discourse.config import parse_settings
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.connector_simulation.wire import Answer, Call
from tests.test_connector_discourse import Forum, forum

__all__ = ["forum"]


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
    inside = service.inside.partition(":")[2]
    assert f"/t/{inside}.json" not in forum.paths()


@pytest.mark.parametrize("path", ["/c/6/show.json", "/latest.json"])
@pytest.mark.parametrize("status", [403, 404])
async def test_a_refused_category_closes_its_topics(forum: Forum, path: str, status: int) -> None:
    _, cursor = await forum.full()
    site = forum.service.first.partition(":")[0]
    # So many that a short list would not be believed.
    cursor["known"].update({f"{site}:{n}": "a|b|c|6" for n in range(1000, 1030)})
    handle = forum.service.answer

    def refuse(call: Call) -> Answer:
        ours = call.path == path and call.query.get("category", "6") == "6"
        return Answer(status, json={}) if ours else handle(call)

    forum.service.answer = refuse  # type: ignore[method-assign]
    changes, cursor, full_pass = await forum.delta(cursor)
    assert not full_pass and len(changes) == 31
    assert all(change.permission_revoked for change in changes)
    assert forum.service.inside not in cursor["known"] and len(cursor["known"]) == 3
    items, _ = await forum.full()
    assert forum.service.inside not in items
    assert await forum.gone(forum.service.inside) == {forum.service.inside}


@pytest.mark.parametrize("path", ["/c/6/show.json", "/latest.json"])
async def test_an_unclear_answer_about_a_category_removes_nothing(forum: Forum, path: str) -> None:
    _, cursor = await forum.full()
    handle = forum.service.answer

    def unclear(call: Call) -> Answer:
        ours = call.path == path and call.query.get("category", "6") == "6"
        return Answer(400, json={}) if ours else handle(call)

    forum.service.answer = unclear  # type: ignore[method-assign]
    changes, after, _ = await forum.delta(cursor)
    assert changes == [] and set(after["known"]) == set(cursor["known"])
    if path == "/latest.json":
        assert await forum.gone(forum.service.inside) == set()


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


@pytest.mark.parametrize(
    ("answer", "gone"),
    [
        (Answer(403, json={}), True),
        (Answer(404, json={}), True),
        (Answer(422, json={}), False),
        (Answer(200, json={"id": 1}), True),
    ],
)
async def test_a_listed_topic_that_answers_strangely(
    forum: Forum, answer: Answer, gone: bool
) -> None:
    """Nothing in the lists changed; the topic is read in its turn."""
    _, cursor = await forum.full()
    forum.faults["/t/100.json"] = answer
    changes, after, _ = await forum.delta(cursor)
    assert [change.is_deleted for change in changes] == ([True] if gone else [])
    assert (forum.service.first in after["known"]) is not gone


@pytest.mark.parametrize("change", ["all hidden", "category refused", "moved"])
async def test_a_topic_that_nobody_may_read_leaves_in_its_turn(forum: Forum, change: str) -> None:
    _, cursor = await forum.full()
    topic = forum.service.topics[100]
    if change == "all hidden":
        for post in topic["posts"]:
            post["hidden"] = True
        for _ in range(25):
            topic["posts"].append({**topic["posts"][0], "id": 900 + len(topic["posts"])})
    elif change == "moved":
        view = {**topic, "category_id": 7, "post_stream": {"posts": topic["posts"]}}
        forum.faults["/t/100.json"] = Answer(200, json=view)
    else:
        forum.faults["/c/5/show.json"] = Answer(403, json={})
    state = {**walker.start(parse_settings(forum.credential()), cursor["known"])}
    state.update(phase="confirm", ask=[forum.service.first], seen=cursor["known"])
    changes, after, _ = await forum.delta(state)
    assert [change.provider_item_id for change in changes if change.is_deleted] == [
        forum.service.first
    ]
    assert forum.service.first not in after["known"]


async def test_another_forum_or_choice_during_a_pass(forum: Forum) -> None:
    page = await forum.adapter.list_items(**forum.args({}))
    cursor = page.next_cursor or {}
    with pytest.raises(ConnectorPermissionError, match="forum changed"):
        await forum.adapter.list_items(**forum.args({**cursor, "site": "other"}))
    # Another choice of categories starts the walk again; a delta keeps what is known.
    again = await forum.adapter.list_items(**forum.args({**cursor, "index": 9}, category_ids=["6"]))
    assert [item.provider_item_id for item in again.items] == [forum.service.inside]
    _, done = await forum.full()
    page = await forum.adapter.delta_sync(**forum.args(done))
    changes, after, _ = await forum.delta(page.next_cursor or {}, category_ids=["6"])
    assert {c.provider_item_id for c in changes if c.is_deleted} == set(done["known"]) - {
        forum.service.inside
    }
    assert set(after["known"]) == {forum.service.inside}
