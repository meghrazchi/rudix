"""Intercom connector: full pass, delta, deletions, and downloads."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.intercom import client, listing, plugin
from app.domains.connectors.providers.intercom.registration import REGISTRATION
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    Download,
    MissingItem,
    default_sync_adapter_registry,
)
from app.domains.connectors.services.setup_schema import setup_fields
from tests.connector_contract import setup_problems, shared_state
from tests.test_connector_intercom_support import (
    CONNECTION,
    ORG,
    FakeIntercom,
    article,
    call,
    credential,
    delta,
    error,
    full,
    internal,
    now,
    talk,
)

WITH_TALKS = credential(include_conversations=True)


@pytest.fixture
def fake() -> FakeIntercom:
    fake = FakeIntercom()
    fake.articles = [article(1), article(2), article(3, state="draft")]
    fake.internal = [internal(10), internal(11)]
    fake.published = {10}
    fake.talks = [talk(20), talk(21, state="open")]
    return fake


def _missing(*ids: str) -> list[MissingItem]:
    return [MissingItem(i, "wiki_page") for i in ids]


async def _find_gone(fake: FakeIntercom, cred: dict[str, Any], *ids: str) -> set[str]:
    return await fake.adapter().find_gone(
        items=_missing(*ids), provider_source_id=None, decrypted_credential=cred
    )


async def _download(fake: FakeIntercom, item_id: str, cred: dict[str, Any] = WITH_TALKS) -> Any:
    return await fake.adapter().download_file_content(
        provider_item_id=item_id, mime_type="text/plain", decrypted_credential=cred
    )


async def test_registration_and_contract(fake: FakeIntercom) -> None:
    assert default_sync_adapter_registry.require("intercom") is plugin.ADAPTER
    assert setup_problems(REGISTRATION, plugin.ADAPTER) == []
    assert shared_state(plugin.ADAPTER) == []
    fields = {field.name: field for field in setup_fields(REGISTRATION)}
    assert [name for name, field in fields.items() if field.step == "connect"] == [
        "workspace_address"
    ]
    assert fields["include_conversations"].definition["default"] is False
    await run_adapter_contract_suite(
        fake.adapter(), organization_id=ORG, connection_id=CONNECTION, credential=credential()
    )


@pytest.mark.parametrize(
    "address", ["app.evil.example", "app.xx.intercom.com", "app.intercom.com.evil.example", ""]
)
def test_sign_in_address_is_one_of_three(address: str) -> None:
    oauth = REGISTRATION.oauth
    assert oauth is not None
    with pytest.raises(ValueError, match="workspace_address"):
        oauth.resolve_endpoint(oauth.authorization_endpoint, {"workspace_address": address})


async def test_drafts_and_conversations_stay_out_by_default(fake: FakeIntercom) -> None:
    items, cursor = await full(fake, credential())
    assert set(items) == {"article:1", "article:2", "internal:10"}
    assert not [path for path in fake.paths() if path.startswith("/conversations")]
    assert cursor["phase"] == "done"
    assert cursor["known"] == ["article:1", "article:2", "internal:10"]
    assert set(cursor) == {"phase", "started_at", "workspace", "known"}


async def test_every_page_is_read_with_one_size(fake: FakeIntercom) -> None:
    fake.articles = [article(number) for number in range(1, 6)]
    fake.talks = [talk(number, updated_at=now() - 9000 + number) for number in range(20, 25)]
    items, _ = await full(fake, WITH_TALKS, page_size=2)
    assert len([i for i in items if i.startswith("article")]) == 5
    assert len([i for i in items if i.startswith("conversation")]) == 5
    sizes = {c.url.params.get("per_page") for c in fake.calls if c.url.path == "/articles"}
    assert sizes == {"2"}


async def test_delta_reports_changes_and_removals(fake: FakeIntercom) -> None:
    before, cursor = await full(fake, WITH_TALKS)
    assert "conversation:20" in before and "conversation:21" not in before
    same, gone, repeated = await delta(fake, WITH_TALKS, cursor)
    assert gone == set() and repeated is not None
    assert {i: same[i].content_hash for i in same} == {i: before[i].content_hash for i in same}

    fake.articles[0]["body"] = "<p>Changed</p>"
    fake.articles[1]["state"] = "draft"
    fake.published = set()
    fake.talks[0].update(state="open", updated_at=now() + 5)
    fake.talks[1].update(state="closed", updated_at=now() + 5)
    fake.deleted = [
        {"id": "30", "deleted_at": now() + 5},
        {"id": "31", "deleted_at": now() - 90_000},
    ]
    changed, gone, after = await delta(fake, WITH_TALKS, repeated)
    assert changed["article:1"].content_hash != before["article:1"].content_hash
    assert set(changed) == {"article:1", "conversation:21"}
    assert gone == {"article:2", "internal:10", "conversation:20", "conversation:30"}
    assert after is not None and after["known"] == ["article:1"]


async def test_deleted_conversations_over_several_pages(
    fake: FakeIntercom, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(listing, "DELETED_PER_PAGE", 1)
    _, cursor = await full(fake, WITH_TALKS)
    fake.deleted = [{"id": str(n), "deleted_at": now() + 5} for n in (40, 41)]
    fake.deleted += [{"id": str(n), "deleted_at": 5} for n in (42, 43)]
    _, gone, _ = await delta(fake, WITH_TALKS, cursor)
    assert gone == {"conversation:40", "conversation:41"}
    asked = [c.url.params["page"] for c in fake.calls if c.url.path == "/conversations/deleted"]
    assert asked == ["1", "2", "3"]


async def test_article_that_slipped_through_the_pages_stays(fake: FakeIntercom) -> None:
    _, cursor = await full(fake, credential())
    fake.skipped = {"2"}
    _, gone, after = await delta(fake, credential(), cursor)
    assert gone == set()
    assert after is not None and "article:2" in after["known"]


async def test_much_missing_asks_for_a_full_pass(
    fake: FakeIntercom, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake.articles = [article(number) for number in range(1, 31)]
    _, cursor = await full(fake, credential())
    everything, fake.articles = fake.articles, []
    assert (await delta(fake, credential(), cursor))[1:] == (set(), None)
    # Few of many, but more than one run reads one by one.
    fake.articles = everything[3:]
    monkeypatch.setattr(listing, "MAX_MISSING_CHECKS", 2)
    assert (await delta(fake, credential(), cursor))[1:] == (set(), None)


async def test_other_workspace_needs_a_full_pass(fake: FakeIntercom) -> None:
    _, cursor = await full(fake, credential())
    fake.me["app"]["id_code"] = "ws2"
    assert await delta(fake, credential(), cursor) == ({}, set(), None)


async def test_wrong_region_and_missing_workspace_are_refused(fake: FakeIntercom) -> None:
    fake.me["app"]["region"] = "EU"
    with pytest.raises(ConnectorPermissionError, match="another region"):
        await full(fake, credential())
    fake.me["app"] = {"id_code": "ws1"}
    assert (await full(fake, credential()))[0]
    for app in (None, {"id_code": "a/../b"}):
        fake.me["app"] = app
        with pytest.raises(ConnectorProviderUnavailableError, match="which workspace"):
            await full(fake, credential())


async def test_unreadable_cursor_is_an_error(fake: FakeIntercom) -> None:
    with pytest.raises(ConnectorProviderUnavailableError, match="position"):
        await fake.adapter().list_items(
            **call(decrypted_credential=credential(), cursor={"phase": "x", "workspace": "ws1"})
        )


async def test_published_ids_over_many_pages(
    fake: FakeIntercom, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(listing, "SEARCH_PAGE_SIZE", 1)
    monkeypatch.setattr(listing, "SEARCH_PAGES_PER_CALL", 2)
    fake.internal = [internal(number) for number in range(1, 6)]
    fake.published = {1, 2, 3, 5}
    items, _ = await full(fake, credential(include_articles=False))
    assert set(items) == {"internal:1", "internal:2", "internal:3", "internal:5"}
    assert "/articles" not in fake.paths()
    monkeypatch.setattr(listing, "MAX_INTERNAL_ARTICLES", 3)
    with pytest.raises(ConnectorPermissionError, match="more internal articles"):
        await full(fake, credential())


async def test_internal_articles_over_several_pages(fake: FakeIntercom) -> None:
    fake.internal = [internal(number) for number in range(1, 6)]
    fake.published = {1, 5}
    items, cursor = await full(fake, credential(), page_size=2)
    assert {i for i in items if i.startswith("internal")} == {"internal:1", "internal:5"}
    assert "published" not in cursor


async def test_conversations_switched_off_during_a_run_are_not_read(fake: FakeIntercom) -> None:
    cursor: dict[str, Any] = {}
    while cursor.get("phase") != "conversations":
        page = await fake.adapter().list_items(
            **call(decrypted_credential=WITH_TALKS, cursor=cursor)
        )
        assert page.next_cursor is not None
        cursor = page.next_cursor
    page = await fake.adapter().list_items(**call(decrypted_credential=credential(), cursor=cursor))
    assert (page.items, (page.next_cursor or {})["phase"]) == ([], "done")
    assert "/conversations/search" not in fake.paths()


async def test_too_many_articles_are_refused(
    fake: FakeIntercom, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(listing, "MAX_ARTICLES", 1)
    with pytest.raises(ConnectorPermissionError, match="more articles"):
        await full(fake, credential())


async def test_list_without_an_end_is_an_error(
    fake: FakeIntercom, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(listing, "MAX_GROWTH_PAGES", 1)
    fake.answers["/articles"] = [
        httpx.Response(200, json={"data": [], "pages": {"page": n, "total_pages": n + 1}})
        for n in range(1, 9)
    ]
    with pytest.raises(ConnectorProviderUnavailableError, match="no end"):
        await full(fake, credential())


async def test_rejected_search_cursor_starts_the_search_again(fake: FakeIntercom) -> None:
    only = credential(
        include_articles=False, include_internal_articles=False, include_conversations=True
    )
    fake.talks = [talk(number, updated_at=now() - 9000 + number) for number in range(20, 23)]
    first = await fake.adapter().list_items(
        **call(decrypted_credential=only, cursor={}, page_size=2)
    )
    state = first.next_cursor
    assert state is not None and state["after"] == "2"
    path = "/conversations/search"
    fake.answers[path] = [error(400, "client_error")]
    again = await fake.adapter().list_items(**call(decrypted_credential=only, cursor=state))
    assert again.items == [] and again.next_cursor is not None
    assert (again.next_cursor["after"], again.next_cursor["restarts"]) == (None, 1)
    page = await fake.adapter().list_items(
        **call(decrypted_credential=only, cursor=again.next_cursor)
    )
    assert len(page.items) == 3
    for stuck in ({**state, "restarts": 3}, {**state, "after": None}):
        fake.answers[path] = [error(400, "client_error")]
        with pytest.raises(ConnectorContentError):
            await fake.adapter().list_items(**call(decrypted_credential=only, cursor=stuck))


async def test_conversation_that_cannot_be_read_leaves(fake: FakeIntercom) -> None:
    _, cursor = await full(fake, WITH_TALKS)
    fake.talks[0]["updated_at"] = now() + 5
    for status in (403, 404):
        fake.answers["/conversations/20"] = [error(status, "token_unauthorized")]
        _, gone, _ = await delta(fake, WITH_TALKS, cursor)
        assert "conversation:20" in gone
    # In a full pass it is only left out; ``find_gone`` decides.
    fake.answers["/conversations/20"] = [error(403)]
    items, _ = await full(fake, WITH_TALKS)
    assert "conversation:20" not in items


@pytest.mark.parametrize("problem", [400, 422, "too large"])
async def test_one_unreadable_conversation_stays_known(
    fake: FakeIntercom, monkeypatch: pytest.MonkeyPatch, problem: int | str
) -> None:
    fake.talks.append(talk(22))
    before, cursor = await full(fake, WITH_TALKS)
    path = "/conversations/20"
    large = httpx.Response(200, content=b" " * 100_001)
    if problem == "too large":
        monkeypatch.setattr(client, "MAX_RESPONSE_BYTES", 100_000)
    fake.answers[path] = [large if problem == "too large" else error(int(problem))] * 5
    first, _ = await full(fake, WITH_TALKS)
    second, _ = await full(fake, WITH_TALKS)
    assert set(first) == set(before)
    changed, known = first["conversation:20"], before["conversation:20"]
    assert changed.content_hash != known.content_hash
    assert (changed.title, changed.access) == (known.title, known.access)
    assert second["conversation:20"].content_hash == changed.content_hash
    fake.talks[0]["updated_at"] = now() + 5
    items, gone, _ = await delta(fake, WITH_TALKS, cursor)
    assert "conversation:20" not in gone
    assert items["conversation:20"].content_hash == changed.content_hash
    # The text of the last sync stays, and a missing item is not taken for a deleted one.
    with pytest.raises(ConnectorContentError):
        await _download(fake, "conversation:20")
    assert await _find_gone(fake, WITH_TALKS, "conversation:20") == set()
    assert fake.answers[path] == []


async def test_a_temporary_error_of_one_conversation_stops_the_run(fake: FakeIntercom) -> None:
    fake.answers["/conversations/20"] = [error(503)]
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(fake, WITH_TALKS)


async def test_find_gone(fake: FakeIntercom) -> None:
    fake.talks.append(talk(22, updated_at=now() - 86_400 * 400))
    ids = [f"article:{n}" for n in (1, 3, 9)] + [f"internal:{n}" for n in (10, 11, 19)]
    ids += [f"conversation:{n}" for n in (20, 21, 22, 29)]
    gone = await _find_gone(fake, WITH_TALKS, *ids)
    assert set(ids) - gone == {"article:1", "internal:10", "conversation:20"}
    # What is not chosen any more goes without a question.
    asked = len(fake.calls)
    only_internal = credential(include_articles=False)
    assert await _find_gone(fake, only_internal, "article:1", "conversation:20") == {
        "article:1",
        "conversation:20",
    }
    assert len(fake.calls) == asked


async def test_find_gone_with_a_refusal(fake: FakeIntercom) -> None:
    fake.answers["/conversations/20"] = [error(403, "token_unauthorized")]
    assert await _find_gone(fake, WITH_TALKS, "conversation:20") == {"conversation:20"}
    fake.answers["/articles/1"] = [error(403)]
    with pytest.raises(ConnectorPermissionError):
        await _find_gone(fake, WITH_TALKS, "article:1")


async def test_downloads_match_the_listing(fake: FakeIntercom) -> None:
    items, _ = await full(fake, WITH_TALKS)
    for item_id, item in items.items():
        download = await _download(fake, item_id)
        assert isinstance(download, Download)
        assert download.access == item.access
        assert download[2] == "text/plain" and item.title in download[0].decode()
    assert (await _download(fake, "article:1"))[1] == "Article 1.txt"


async def test_download_of_what_is_not_offered(fake: FakeIntercom) -> None:
    for item_id in ("article:3", "conversation:21", "folder:1", "article:x"):
        assert await _download(fake, item_id) is None
    with pytest.raises(ConnectorContentError, match="no longer exists"):
        await _download(fake, "article:99")


async def test_download_sees_a_limit_set_meanwhile(fake: FakeIntercom) -> None:
    items, _ = await full(fake, credential())
    fake.articles[0]["help_center_audience"] = "restricted"
    download = await _download(fake, "article:1")
    assert items["article:1"].access.mode == "public_in_source"
    assert [reader.provider_id for reader in download.access.readers] == ["teammates"]
