"""Linear adapter against the simulated workspace: passes, access, settings, and downloads."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from app.domains.connectors.providers.linear import adapter as adapter_module
from app.domains.connectors.providers.linear import directory, walker
from app.domains.connectors.providers.linear.adapter import LinearConnectorAdapter
from app.domains.connectors.providers.linear.config import parse_settings
from app.domains.connectors.providers.linear.registration import MAX_TEAMS
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    DeltaPage,
)
from tests.connector_simulation.providers.linear import Linear
from tests.connector_simulation.wire import Call

ORG, CONNECTION = str(uuid4()), str(uuid4())
TOKEN = "placeholder"


class Desk:
    """One adapter connected to one simulated workspace."""

    def __init__(self) -> None:
        self.service = Linear("alpha")
        self.service.auth.access = TOKEN
        self.now = datetime.now(UTC)
        self.asked: list[dict[str, Any]] = []
        self.replace: Callable[[dict[str, Any]], httpx.Response | None] = lambda body: None
        self.adapter = LinearConnectorAdapter(
            transport=httpx.MockTransport(self._answer), now=lambda: self.now
        )
        self.credential: dict[str, Any] = {
            "access_token": TOKEN,
            "connection_scope": f"{ORG}:{CONNECTION}",
            **self.service.settings,
        }

    def _answer(self, request: httpx.Request) -> httpx.Response:
        call = Call.of(request)
        self.asked.append(call.json)
        return self.replace(call.json) or self.service.answer(call)

    def _arguments(self, cursor: dict[str, Any], page_size: int, source: str | None) -> Any:
        return {
            "organization_id": ORG,
            "connection_id": CONNECTION,
            "external_source_id": str(UUID(int=7)) if source else None,
            "provider_source_id": source,
            "decrypted_credential": self.credential,
            "cursor": json.loads(json.dumps(cursor)),
            "page_size": page_size,
        }

    async def full(
        self, *, page_size: int = 2, source: str | None = None
    ) -> tuple[dict[str, NormalizedExternalItem], dict[str, Any]]:
        """All items, and the cursor the engine keeps: that of the last request."""
        items: dict[str, NormalizedExternalItem] = {}
        cursor: dict[str, Any] = {}
        while True:
            page = await self.adapter.list_items(**self._arguments(cursor, page_size, source))
            items.update({item.provider_item_id: item for item in page.items})
            if not page.has_more:
                return items, cursor
            assert page.next_cursor is not None
            cursor = page.next_cursor

    async def delta(self, cursor: dict[str, Any], *, page_size: int = 2) -> DeltaPage:
        """All changes as one page, with the cursor for the next run."""
        found = DeltaPage()
        while True:
            page = await self.adapter.delta_sync(**self._arguments(cursor, page_size, None))
            found.items += page.items
            found.next_cursor, found.full_pass_needed = page.next_cursor, page.full_pass_needed
            if not page.has_more:
                return found
            assert page.next_cursor is not None
            cursor = page.next_cursor

    async def text(self, item_id: str) -> str:
        found = await self.adapter.download_file_content(
            provider_item_id=item_id, mime_type="text/plain", decrypted_credential=self.credential
        )
        assert found is not None
        return found[0].decode()


@pytest.fixture
def desk() -> Desk:
    return Desk()


async def test_contract(desk: Desk) -> None:
    # With the clock of production.
    desk.adapter = LinearConnectorAdapter(transport=httpx.MockTransport(desk._answer))
    await run_adapter_contract_suite(
        desk.adapter, organization_id=ORG, connection_id=CONNECTION, credential=desk.credential
    )


async def test_full_pass_brings_chosen_items_with_the_same_hashes_every_time(desk: Desk) -> None:
    first, cursor = await desk.full()
    again, _ = await desk.full(page_size=100)
    assert set(first) == set(desk.service.expected)
    assert {i: x.content_hash for i, x in first.items()} == {
        i: x.content_hash for i, x in again.items()
    }
    assert cursor["kind"] == "done"
    assert desk.service.name not in json.dumps(cursor), "a cursor holds no text"
    issue = first[f"issue:{desk.service.first['id']}"]
    assert issue.provider_parent_id == f"team:{desk.service.eng['id']}"
    assert issue.source_url == desk.service.first["url"]
    assert first[f"issue:{desk.service.third['id']}"].metadata == {"archived": True}


async def test_text_of_an_issue_and_a_project(desk: Desk) -> None:
    text = await desk.text(f"issue:{desk.service.first['id']}")
    assert text.startswith(
        "ENG-1 Login fails\n\nStatus: In Progress\nPriority: High\nAssignee: olga\nLabels: Bug\n\n"
        "The page stays white alpha\n\ngina ("
    )
    text = await desk.text(f"project:{desk.service.project['id']}")
    assert "Lead: ben\nStart: 2026-01-01\n" in text and "ben [on track] (" in text
    assert "HID" not in text, "a private team of a project is not everybody's business"


async def test_a_quiet_delta_changes_no_hash(desk: Desk) -> None:
    items, cursor = await desk.full()
    page = await desk.delta(cursor)
    assert page.next_cursor is not None and page.next_cursor["kind"] == "done"
    for change in page.items:
        if change.item is not None:
            assert change.item.content_hash == items[change.provider_item_id].content_hash


async def test_changes_and_removals_arrive(desk: Desk) -> None:
    items, cursor = await desk.full()
    desk.service.edit()
    desk.service.delete()
    changes = {change.provider_item_id: change for change in (await desk.delta(cursor)).items}
    edited = changes[f"issue:{desk.service.first['id']}"].item
    assert edited is not None
    assert edited.content_hash != items[edited.provider_item_id].content_hash
    for row, kind in (
        (desk.service.second, "issue"),
        (desk.service.project, "project"),
        (desk.service.guide, "document"),
    ):
        assert changes[f"{kind}:{row['id']}"].is_deleted


async def test_item_that_disappears_between_two_requests_is_removed(desk: Desk) -> None:
    _, cursor = await desk.full()
    item = desk.service.add_item("Short life", "gone soon")

    def lose(body: dict[str, Any]) -> httpx.Response | None:
        if "query Issues(" in body["query"]:
            desk.service.rows["issues"].pop()
            desk.replace = lambda _: None
        return None

    desk.replace = lose
    changes = {change.provider_item_id: change for change in (await desk.delta(cursor)).items}
    assert changes[item].is_deleted


async def test_changes_elsewhere_do_not_stop_the_delta(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pages with nothing but teams nobody chose are read together, a few at a time."""
    monkeypatch.setattr(walker, "MAX_FOREIGN_CALLS", 2)
    _, cursor = await desk.full()
    wanted = desk.service.add_item("In the middle", "found")
    for number in range(9):
        desk.service._issue(desk.service.ops, f"Foreign {number}", "secret", expected=False)
    desk.asked.clear()
    page = await desk.delta(cursor, page_size=1)
    assert wanted in {change.provider_item_id for change in page.items if change.item}
    answers = [body for body in desk.asked if "ChangedIssues" in body["query"]]
    assert answers and not any("title" in body["query"] for body in answers)


async def test_archived_items_can_be_left_out(desk: Desk) -> None:
    desk.credential["include_archived"] = "false"
    items, cursor = await desk.full()
    archived = f"issue:{desk.service.third['id']}"
    assert archived not in items
    desk.service.first["archivedAt"] = desk.service.tick().isoformat()  # no new updatedAt
    changes = {change.provider_item_id: change for change in (await desk.delta(cursor)).items}
    assert changes[f"issue:{desk.service.first['id']}"].is_deleted


async def test_only_issues(desk: Desk) -> None:
    desk.credential.update(include_projects=False, include_documents=False)
    items, _ = await desk.full()
    assert {item_id.split(":")[0] for item_id in items} == {"issue"}


async def test_a_job_for_one_team_reads_only_that_team(desk: Desk) -> None:
    items, _ = await desk.full(source=desk.service.sec["id"])
    assert {item.provider_parent_id for item in items.values()} == {
        f"team:{desk.service.sec['id']}"
    }
    assert {item.external_source_id for item in items.values()} == {UUID(int=7)}


@pytest.mark.parametrize("change", ["settings", "team", "trash"])
async def test_delta_asks_for_a_full_pass_when_changes_are_not_enough(
    desk: Desk, change: str
) -> None:
    _, cursor = await desk.full()
    if change == "settings":
        desk.credential["include_documents"] = False
    elif change == "team":
        desk.service.access_lost()
    else:
        desk.now += timedelta(days=30)
    page = await desk.delta(cursor)
    assert page.full_pass_needed and page.items == []


async def test_settings_changed_during_a_full_pass_stop_it(desk: Desk) -> None:
    page = await desk.adapter.list_items(**desk._arguments({}, 2, None))
    assert page.next_cursor is not None
    desk.credential["include_documents"] = False
    with pytest.raises(ConnectorContentError, match="settings changed"):
        await desk.adapter.list_items(**desk._arguments(page.next_cursor, 2, None))


async def test_no_chosen_team_can_be_opened(desk: Desk) -> None:
    desk.credential["team_ids"] = [str(uuid4())]
    with pytest.raises(ConnectorPermissionError, match="None of the chosen Linear teams"):
        await desk.full()


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({}, "No Linear team is selected"),
        ({"team_ids": "ENG"}, "No Linear team is selected"),
        ({"team_ids": ["ENG"]}, "chosen from the list"),
        ({"team_ids": [str(uuid4()) for _ in range(MAX_TEAMS + 1)]}, "At most 200"),
        ({"team_ids": [str(uuid4())], "include_archived": "maybe"}, "must be true or false"),
    ],
)
def test_bad_settings_are_explained(config: dict[str, Any], message: str) -> None:
    with pytest.raises(ConnectorContentError, match=message):
        parse_settings(config)


# -- downloads -----------------------------------------------------------------------------


async def test_download_uses_the_listed_text_once_and_then_reads_again(desk: Desk) -> None:
    items, _ = await desk.full()
    item_id = f"issue:{desk.service.fourth['id']}"
    desk.asked.clear()
    kept = await desk.text(item_id)
    assert desk.asked == []
    assert await desk.text(item_id) == kept
    assert desk.asked
    assert kept.count(" of 60") == 60, "comments beyond the first page are read too"
    assert items[item_id].metadata == {"archived": False}


async def test_long_texts_are_not_kept(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await desk.full()  # now it is kept, and the next listing must not leave it behind
    monkeypatch.setattr(adapter_module, "MAX_KEPT_CHARS", 10)
    await desk.full()
    desk.asked.clear()
    await desk.text(f"issue:{desk.service.first['id']}")
    assert len(desk.asked) == 1


async def test_download_of_what_is_gone_or_never_was(desk: Desk) -> None:
    desk.service.delete()
    for row in (desk.service.second, desk.service.ops):
        with pytest.raises(ConnectorContentError, match="no longer exists"):
            await desk.text(f"issue:{row['id']}")
    for item_id in ("issue:1", "team:x", f"cycle:{uuid4()}"):
        assert (
            await desk.adapter.download_file_content(
                provider_item_id=item_id, mime_type=None, decrypted_credential=desk.credential
            )
            is None
        )


async def test_a_very_long_discussion_keeps_its_newest_comments(desk: Desk) -> None:
    for number in range(900):
        desk.service._comment(desk.service.second, f"remark {number}.", user=desk.service.ben)
    text = await desk.text(f"issue:{desk.service.second['id']}")
    assert text.count("remark ") == 775
    assert "remark 899." in text and "remark 0." not in text


async def test_owner_that_vanishes_while_its_comments_are_read_is_an_error(desk: Desk) -> None:
    desk.replace = lambda body: (
        httpx.Response(200, json={"data": {"issues": {"nodes": []}}})
        if "query IssueComments(" in body["query"]
        else None
    )
    with pytest.raises(ConnectorProviderUnavailableError, match="incomplete page"):
        await desk.text(f"issue:{desk.service.fourth['id']}")


# -- access --------------------------------------------------------------------------------


async def readers(desk: Desk, team: dict[str, Any]) -> set[str]:
    groups = await desk.adapter.fetch_group_members(
        group_ids=[f"team:{team['id']}", "other:1"], decrypted_credential=desk.credential
    )
    assert [group.group_id for group in groups] == [f"team:{team['id']}"]
    return {(member.email or "").split("@")[0] for member in groups[0].members}


async def test_items_name_their_teams(desk: Desk) -> None:
    items, _ = await desk.full()
    project = items[f"project:{desk.service.project['id']}"]
    group = AccessPrincipal.group(f"team:{desk.service.eng['id']}")
    assert project.access == ItemAccess.restricted([group])
    assert items[f"document:{desk.service.plan['id']}"].access == project.access


async def test_public_team_is_open_to_everybody_but_guests(desk: Desk) -> None:
    # gina is a guest inside of ENG, not of OPS; zoe is disabled and robot is no person.
    assert await readers(desk, desk.service.eng) == {"olga", "ben", "gina"}
    assert await readers(desk, desk.service.ops) == {"olga", "ben"}


@pytest.mark.parametrize("visibility", ["private", "restricted", "something new"])
async def test_other_teams_are_open_to_their_members(desk: Desk, visibility: str) -> None:
    desk.service.eng["members"].append(desk.service.ben)
    desk.service.sec["visibility"] = visibility
    desk.service.sec["members"] = [desk.service.olga]
    assert await readers(desk, desk.service.sec) == {"olga"}


async def test_removed_member_and_hidden_team(desk: Desk) -> None:
    desk.service.sec["members"].remove(desk.service.ben)
    assert await readers(desk, desk.service.sec) == {"olga"}
    desk.service.sec["members"].clear()
    assert await readers(desk, desk.service.sec) == set()


async def test_large_teams_are_read_to_the_end(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(directory, "MEMBERS_PER_TEAM", 1)
    monkeypatch.setattr(directory, "LIST_PAGE", 1)
    assert await readers(desk, desk.service.eng) == {"olga", "ben", "gina"}
    monkeypatch.setattr(directory, "MAX_LIST_PAGES", 1)
    with pytest.raises(ConnectorProviderUnavailableError, match="more people"):
        await readers(desk, desk.service.eng)
    desk.service.eng["visibility"] = "private"
    with pytest.raises(ConnectorProviderUnavailableError, match="more members"):
        await readers(desk, desk.service.eng)


async def test_group_answer_without_teams_is_an_error(desk: Desk) -> None:
    desk.replace = lambda body: httpx.Response(200, json={"data": {"teams": None}})
    with pytest.raises(ConnectorProviderUnavailableError, match="incomplete page"):
        await readers(desk, desk.service.eng)


# -- choosing teams --------------------------------------------------------------------------


async def test_teams_to_choose_from(desk: Desk) -> None:
    found = []
    cursor = None
    while True:
        page = await desk.adapter.discover_sources(
            decrypted_credential=desk.credential, cursor=cursor, page_size=1
        )
        found += page.sources
        cursor = page.next_cursor
        if cursor is None:
            break
    assert {(s.name, s.metadata["private"]) for s in found} == {
        ("Team ENG alpha", False),
        ("Team SEC alpha", True),
        ("Team OPS alpha", False),
    }
    page = await desk.adapter.discover_sources(
        decrypted_credential=desk.credential, query=" team sec "
    )
    assert [source.provider_source_id for source in page.sources] == [desk.service.sec["id"]]
