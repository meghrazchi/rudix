"""The inbox: what a person still may read, rating, follow-up (AU-05)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.application.automations import follow_up as module
from app.domains.automations.recipes import registry
from app.domains.automations.repositories.automations import get
from app.models.automation import Automation
from app.models.automation_result import AutomationResultPart, AutomationResultRead
from app.models.chat import ChatMessage, ChatSession
from app.models.citation import Citation
from app.models.document import DocumentChunk
from app.models.organization_member import OrganizationMember
from tests.automation_api_support import Api, code_of
from tests.automation_support import (
    NOW,
    add_automation,
    add_connection,
    add_document,
    add_result,
    add_synced_document,
    deny,
    fresh,
    make_world,
)

pytest_plugins = [
    "tests.automation_support",
    "tests.automation_api_support",
    "tests.cov_http3_support",
]
pytestmark = [pytest.mark.both_dialects, pytest.mark.asyncio, pytest.mark.isolation]


def _row(title: str) -> dict[str, Any]:
    return {"group": "new", "title": title}


async def test_a_part_needs_every_document_the_model_was_given(api: Api) -> None:
    open_one, secret = (
        await add_document(api.world, "a.pdf"),
        await add_document(api.world, "s.pdf"),
    )
    row = await add_automation(api.world)
    result = await add_result(
        api.world,
        row,
        parts=[
            ({"text": "From both"}, [open_one, secret]),
            (_row("a.pdf"), [open_one]),
            (_row("s.pdf"), [secret]),
            ({"name": "more", "value": 1}, []),
        ],
        summary_counts={"new": 2},
    )
    path = f"/results/{result.id}"
    assert len((await api.call("GET", path)).json()["parts"]) == 4

    await deny(api.world, secret, api.world.users["member"])
    body = (await api.call("GET", path)).json()
    assert [part["content"] for part in body["parts"]] == [
        _row("a.pdf"),
        {"name": "more", "value": 1},
        {},
    ]
    assert body["parts"][-1]["type"] == "hidden"
    assert "s.pdf" not in str(body) and "From both" not in str(body)
    # Not even an admin reads a result of somebody else.
    for who in ("owner", "admin"):
        assert code_of(await api.call("GET", path, who=who)) == (404, "result_not_found")


async def test_access_is_checked_against_the_source_and_its_state(api: Api) -> None:
    connection = await add_connection(api.world)
    synced = await add_synced_document(api.world, connection, "drive.pdf")
    row = await add_automation(api.world)
    result = await add_result(api.world, row, parts=[({"text": "x"}, [synced])])

    async def kinds() -> list[str]:
        body = (await api.call("GET", f"/results/{result.id}")).json()
        return [part["type"] for part in body["parts"]]

    assert await kinds() == ["text"]
    connection = await fresh(api.world.session, connection)
    connection.status = "disabled"
    await api.world.session.commit()
    assert await kinds() == ["hidden"]


async def test_a_part_whose_source_row_is_gone_is_hidden(api: Api) -> None:
    document = await add_document(api.world)
    result = await add_result(
        api.world, await add_automation(api.world), parts=[({"text": "x"}, [document])]
    )
    part = (await api.world.session.execute(select(AutomationResultPart))).scalar_one()
    part.source_count = 2
    await api.world.session.commit()
    body = (await api.call("GET", f"/results/{result.id}")).json()
    assert [part["type"] for part in body["parts"]] == ["hidden"]


async def test_results_for_admins_are_hidden_after_the_role_is_gone(api: Api) -> None:
    row = await add_automation(api.world, owner="admin", recipe_key="source_problems")
    problem = {"group": "source_problems", "name": "Wiki"}
    result = await add_result(api.world, row, parts=[(problem, [])])
    path = f"/results/{result.id}"
    assert "Wiki" in (await api.call("GET", path, who="admin")).text
    member = (
        await api.world.session.execute(
            select(OrganizationMember).where(
                OrganizationMember.user_id == api.world.user_id("admin")
            )
        )
    ).scalar_one()
    member.role = "member"
    await api.world.session.commit()
    answer = await api.call("GET", path, who="admin")
    assert "Wiki" not in answer.text
    assert answer.json()["parts"] == [{"type": "hidden", "content": {}}]
    assert registry.get_recipe("source_problems") is not None


async def test_the_list_is_paged_filtered_and_counts_unread(api: Api) -> None:
    first, second = await add_automation(api.world), await add_automation(api.world)
    results = [
        await add_result(api.world, first, created_at=NOW - timedelta(hours=hour))
        for hour in (1, 1, 2)
    ]
    quiet = await add_result(api.world, second, kind="nothing_new", created_at=NOW)
    await add_result(api.world, second, kind="preview")
    stranger = await make_world(api.world.session, "owner")
    foreign = await add_result(stranger, await add_automation(stranger, owner="owner"))

    seen: list[str] = []
    cursor = None
    for _ in range(4):
        page = (await api.call("GET", "/results", params=_page(cursor))).json()
        seen += [item["id"] for item in page["items"]]
        cursor = page["next_cursor"]
        assert page["unread"] == 3
    assert cursor is None
    assert seen[0] == str(quiet.id) and seen[-1] == str(results[2].id)
    assert sorted(seen) == sorted(str(r.id) for r in (quiet, *results))

    path = f"/results/{results[0].id}"
    for _ in range(2):
        assert (await api.call("PUT", f"{path}/read")).status_code == 204
    assert (await api.call("PUT", f"{path}/rating", json={"rating": "useful"})).status_code == 204
    assert (await api.call("GET", path)).json()["rating"] == "useful"
    assert (await api.call("PUT", f"{path}/rating", json={"rating": "x"})).status_code == 422
    unread = (await api.call("GET", "/results", params={"unread": True})).json()
    assert (unread["unread"], len(unread["items"])) == (2, 2)
    of_second = (await api.call("GET", "/results", params={"automation_id": str(second.id)})).json()
    assert [item["id"] for item in of_second["items"]] == [str(quiet.id)]
    # A cursor of another list and results of others are refused.
    assert (await api.call("GET", "/results", params={"cursor": "abc"})).status_code in (400, 422)
    for result_id in (foreign.id, uuid4(), "x"):
        for method, end, body in (
            ("GET", "", None),
            ("PUT", "/read", None),
            ("PUT", "/rating", {"rating": "useful"}),
            ("POST", "/follow-up", None),
        ):
            answer = await api.call(method, f"/results/{result_id}{end}", json=body)
            assert code_of(answer) == (404, "result_not_found")
    reads = (await api.world.session.execute(select(AutomationResultRead))).scalars().all()
    assert len(reads) == 1


def _page(cursor: str | None) -> dict[str, Any]:
    return {"limit": 1} | ({"cursor": cursor} if cursor else {})


async def test_a_follow_up_holds_only_what_the_person_may_see(api: Api) -> None:
    cited, listed = await add_document(api.world, "a.pdf"), await add_document(api.world, "b.pdf")
    empty, secret = await add_document(api.world, "c.pdf"), await add_document(api.world, "s.pdf")
    chunks = {
        chunk.document_id: chunk.id
        for chunk in (await api.world.session.execute(select(DocumentChunk))).scalars().all()
    }
    await api.world.session.delete(await api.world.session.get(DocumentChunk, chunks[empty.id]))
    await api.world.session.commit()
    row = await add_automation(
        api.world,
        name="Travel",
        recipe_key="repeat_question",
        settings={"question": "Who approves?", "scope": {"mode": "all"}},
    )
    citation = {"document_id": str(cited.id), "snippet": "needs approval"}
    row_of = {"group": "new", "quote": "A quote", "date": "2027-01-01"}
    result = await add_result(
        api.world,
        row,
        parts=[
            (
                {
                    "role": "answer",
                    "text": "The lead [1] [2]",
                    "citations": [
                        citation | {"index": 1, "chunk_id": str(chunks[cited.id])},
                        citation | {"index": 2, "chunk_id": str(uuid4())},
                    ],
                },
                [cited],
            ),
            (row_of | {"title": "b.pdf", "document_id": str(listed.id)}, [listed]),
            ({"group": "new", "title": "c.pdf", "document_id": str(empty.id)}, [empty]),
            ({"name": "more", "value": 2}, []),
            ({"text": "Hidden words"}, [secret]),
        ],
    )
    await deny(api.world, secret, api.world.users["member"])
    answer = await api.call("POST", f"/results/{result.id}/follow-up")
    assert answer.status_code == 201
    assert answer.json()["scope"] == {"mode": "all"}
    session = api.world.session
    chat = (await session.execute(select(ChatSession))).scalar_one()
    assert (str(chat.id), chat.user_id) == (
        answer.json()["chat_session_id"],
        api.world.user_id("member"),
    )
    messages = {
        message.role: message
        for message in (await session.execute(select(ChatMessage))).scalars().all()
    }
    assert messages["user"].content == "Who approves?"
    assert messages["assistant"].content == (
        "The lead [1] [2]\n- b.pdf: 2027-01-01: A quote\n- c.pdf"
    )
    citations = (await session.execute(select(Citation))).scalars().all()
    # The passage that was indexed again is replaced by the first one of its document.
    assert sorted(c.chunk_id for c in citations) == sorted(
        [chunks[cited.id], chunks[cited.id], chunks[listed.id]]
    )


@pytest.mark.parametrize(("hide", "code"), [(True, "result_hidden"), (False, "result_empty")])
async def test_nothing_to_ask_about(api: Api, hide: bool, code: str) -> None:
    document = await add_document(api.world)
    content = {"text": "x"} if hide else {"role": "notice", "code": "not_found"}
    row = await add_automation(api.world)
    result = await add_result(api.world, row, parts=[(content, [document])])
    if hide:
        await deny(api.world, document, api.world.users["member"])
    assert code_of(await api.call("POST", f"/results/{result.id}/follow-up")) == (409, code)
    assert (await api.world.session.execute(select(ChatSession))).first() is None
    assert module._plain({"content": {"name": "removed", "value": 1}}) == ""
    assert (
        await get(api.world.session, organization_id=uuid4(), automation_id=row.id) is None
    ) and isinstance(row, Automation)
