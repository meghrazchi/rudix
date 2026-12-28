"""GitBook connector: listing, changes, deletions, downloads."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.gitbook.adapter import GitBookConnectorAdapter
from app.domains.connectors.providers.gitbook.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.gitbook.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    Download,
    MissingItem,
)
from tests.test_connector_gitbook_support import (
    CONNECTION,
    ORG,
    Fake,
    credential,
    delta,
    full,
    one_delta,
    page,
    role,
    space,
)


def missing(*ids: str) -> list[MissingItem]:
    return [MissingItem(value, "wiki_page") for value in ids]


async def test_contract_and_registration() -> None:
    fake = Fake()
    await run_adapter_contract_suite(
        fake.adapter(), organization_id=ORG, connection_id=CONNECTION, credential=credential()
    )
    assert PROVIDER_KEY == REGISTRATION.key == "gitbook"
    assert isinstance(ADAPTER, GitBookConnectorAdapter)


async def test_full_pass_reads_document_pages_with_their_path() -> None:
    fake = Fake()
    nested = page("p3", updatedAt=None, urls={"app": "https://evil.example.test/x"})
    fake.trees["s1"] = [
        page("p1", pages=[page("p4")]),
        page("g1", "Guides", "group", pages=[nested]),
        page("l1", kind="link"),
        page("c1", kind="computed"),
        {"type": "document"},
        "nonsense",
    ]
    items, cursor = await full(fake)
    assert sorted(items) == ["s1:p1", "s1:p3", "s1:p4"]
    assert items["s1:p3"].metadata == {"path": "Space s1 / Guides", "conditional": False}
    assert items["s1:p3"].source_url == "https://app.gitbook.com/o/o1/s/s1/"
    assert items["s1:p3"].updated_at.year == 1970
    assert items["s1:p3"].provider_parent_id == "s1"
    assert items["s1:p4"].provider_parent_id == "s1:p1"
    assert items["s1:p1"].source_url.endswith("/s1/p1")
    assert cursor["phase"] == "done"
    assert cursor["spaces"]["s1"]["ids"] == ["p1", "p3", "p4"]
    assert "example.test" not in str(cursor)


async def test_pages_are_sliced_and_a_change_in_between_starts_the_space_again() -> None:
    fake = Fake()
    adapter = fake.adapter()
    items, cursor = await full(fake, size=1, adapter=adapter)
    assert sorted(items) == ["s1:p1", "s1:p2"]

    first = await adapter.list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=credential(),
        cursor={},
        page_size=1,
    )
    assert first.next_cursor is not None and first.next_cursor["after"] == "p1"
    fake.spaces["s1"]["revision"] = "r2"
    again = await fake.adapter().list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=credential(),
        cursor=first.next_cursor,
        page_size=1,
    )
    assert [item.provider_item_id for item in again.items] == ["s1:p1"]
    assert cursor["spaces"]["s1"]["ids"] == ["p1", "p2"]


async def test_an_unchanged_space_costs_one_request() -> None:
    fake = Fake()
    _, cursor = await full(fake)
    fake.asked.clear()
    items, gone, last = await delta(fake, cursor)
    assert not items and not gone
    assert [path for path in fake.asked if path.startswith("/spaces/")] == [
        "/spaces/s1/permissions/aggregate"
    ]
    assert last.next_cursor == cursor


async def test_edits_renames_and_removed_pages_arrive() -> None:
    fake = Fake()
    first, cursor = await full(fake)
    fake.spaces["s1"]["revision"] = "r2"
    fake.trees["s1"] = [page("p1", "Renamed")]
    items, gone, _ = await delta(fake, cursor)
    assert gone == {"s1:p2"}
    assert items["s1:p1"].content_hash != first["s1:p1"].content_hash


async def test_a_page_without_time_is_read_again_with_each_revision() -> None:
    fake = Fake()
    fake.trees["s1"] = [page("p1", updatedAt=None)]
    first, cursor = await full(fake)
    fake.spaces["s1"]["revision"] = "r2"
    items, _, _ = await delta(fake, cursor)
    assert items["s1:p1"].content_hash != first["s1:p1"].content_hash


async def test_chosen_collections_take_nested_spaces() -> None:
    fake = Fake()
    fake.collections = [{"id": "c1"}, {"id": "c2", "parent": "c1"}, {"id": "c3", "parent": "c3"}]
    fake.spaces = {
        "s1": space("s1", parent="c2"),
        "s2": space("s2", parent="c3"),
        "s3": space("s3", parent="c1", deletedAt="2026-01-01T00:00:00Z"),
    }
    items, _ = await full(fake, credential(sources=["collection:c1"]))
    assert sorted(items) == ["s1:p1", "s1:p2"]
    by_source, _ = await full(fake, source="space:s2")
    assert not by_source


async def test_a_space_that_left_the_selection_is_removed() -> None:
    fake = Fake()
    fake.spaces["s2"] = space("s2")
    fake.trees["s2"] = [page("p9")]
    both = credential(sources=["space:s1", "space:s2"])
    _, cursor = await full(fake, both)
    items, gone, _ = await delta(fake, cursor, credential(sources=["space:s1"]))
    assert gone == {"s2:p9"} and not items


@pytest.mark.parametrize(
    ("answer", "removed"),
    [
        (404, True),
        (403, True),
        (400, True),
        (httpx.Response(200, json=space("s2", deletedAt="2026-01-01")), True),
        (httpx.Response(200, json=space("s2", organization="other")), True),
        (httpx.Response(200, json=space("s2")), False),
    ],
)
async def test_a_chosen_space_missing_from_the_list(answer: Any, removed: bool) -> None:
    fake = Fake()
    fake.spaces["s2"] = space("s2")
    fake.trees["s2"] = [page("p9")]
    both = credential(sources=["space:s1", "space:s2"])
    _, cursor = await full(fake, both)
    del fake.spaces["s2"]
    fake.fail["/spaces/s2"] = answer
    _, gone, last = await delta(fake, cursor, both)
    assert gone == ({"s2:p9"} if removed else set())
    assert ("s2" in last.next_cursor["spaces"]) is (not removed)
    found = await fake.adapter().find_gone(
        items=missing("s2:p9"), provider_source_id=None, decrypted_credential=both
    )
    assert found == ({"s2:p9"} if removed else set())


async def test_many_pages_missing_at_once_ask_for_a_full_pass() -> None:
    fake = Fake()
    fake.trees["s1"] = [page(f"p{number}") for number in range(25)]
    _, cursor = await full(fake)
    fake.spaces["s1"]["revision"] = "r2"
    fake.trees["s1"] = []
    _, gone, last = await delta(fake, cursor)
    assert last.full_pass_needed and not gone


@pytest.mark.parametrize("status", [403, 404])
async def test_lost_access_to_a_listed_space_removes_its_pages_at_once(status: int) -> None:
    fake = Fake()
    fake.spaces["s2"] = space("s2")
    fake.trees["s2"] = [page(f"p{number}") for number in range(30)]
    both = credential(sources=["space:s1", "space:s2"])
    _, cursor = await full(fake, both)
    fake.fail["/spaces/s2/permissions/aggregate"] = status
    fake.fail["/spaces/s2/content/pages"] = status
    items, gone, last = await delta(fake, cursor, both)
    assert len(gone) == 30 and not items and not last.full_pass_needed
    assert list(last.next_cursor["spaces"]) == ["s1"]
    after, _ = await full(fake, both)
    assert sorted(after) == ["s1:p1", "s1:p2"]
    found = await fake.adapter().find_gone(
        items=missing("s2:p1"), provider_source_id=None, decrypted_credential=both
    )
    assert found == {"s2:p1"}


async def test_the_only_chosen_space_lost_is_removed_while_others_are_listed() -> None:
    fake = Fake()
    fake.spaces["s2"] = space("s2")
    _, cursor = await full(fake)
    del fake.spaces["s1"]
    _, gone, _ = await delta(fake, cursor)
    assert gone == {"s1:p1", "s1:p2"}


async def test_an_unlisted_space_moved_out_of_the_chosen_collection_is_removed() -> None:
    fake = Fake()
    fake.collections = [{"id": "c1"}]
    fake.spaces = {"s1": space("s1", parent="c1"), "s2": space("s2", parent="c1")}
    fake.trees["s2"] = [page("p9")]
    chosen = credential(sources=["collection:c1"])
    _, cursor = await full(fake, chosen)
    del fake.spaces["s2"]
    fake.fail["/spaces/s2"] = httpx.Response(200, json=space("s2"))
    _, gone, _ = await delta(fake, cursor, chosen)
    assert gone == {"s2:p9"}


async def test_an_unreadable_space_does_not_hold_back_a_lost_one() -> None:
    fake = Fake()
    fake.spaces["s2"] = space("s2")
    fake.trees["s2"] = [page("p9")]
    both = credential(sources=["space:s1", "space:s2"])
    _, cursor = await full(fake, both)
    fake.spaces["s2"]["revision"] = "r2"
    fake.fail["/spaces/s2/content/pages"] = 400
    del fake.spaces["s1"]
    _, gone, _ = await delta(fake, cursor, both)
    assert gone == {"s1:p1", "s1:p2"}


async def test_the_last_space_of_the_account_is_asked_for_by_id_when_it_is_not_listed() -> None:
    fake = Fake()
    _, cursor = await full(fake)
    row = fake.spaces.pop("s1")
    fake.fail["/spaces/s1"] = httpx.Response(200, json=row)
    items, gone, _ = await delta(fake, cursor)
    assert not items and not gone
    del fake.fail["/spaces/s1"]
    found = await fake.adapter().find_gone(
        items=missing("s1:p1"), provider_source_id=None, decrypted_credential=credential()
    )
    assert found == {"s1:p1"}
    _, gone, last = await delta(fake, cursor)
    assert gone == {"s1:p1", "s1:p2"}
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        await one_delta(fake, last.next_cursor)


async def test_pages_of_an_unreadable_list_leave_when_their_readers_change() -> None:
    fake = Fake()
    _, cursor = await full(fake)
    fake.spaces["s1"]["revision"] = "r2"
    fake.fail["/spaces/s1/content/pages"] = 400
    fake.roles["s1"] = [role("bob")]
    _, gone, last = await delta(fake, cursor)
    assert gone == {"s1:p1", "s1:p2"}
    assert last.next_cursor["spaces"] == {}


@pytest.mark.parametrize(
    "path", ["/spaces/s2", "/spaces/s2/permissions/aggregate", "/spaces/s2/content/pages"]
)
@pytest.mark.parametrize(
    ("status", "error"),
    [(429, ConnectorRateLimitError), (503, ConnectorProviderUnavailableError)],
)
async def test_a_temporary_error_closes_and_removes_nothing(
    path: str, status: int, error: type[Exception]
) -> None:
    fake = Fake()
    fake.spaces["s2"] = space("s2")
    fake.trees["s2"] = [page("p9")]
    both = credential(sources=["space:s1", "space:s2"])
    _, cursor = await full(fake, both)
    if path == "/spaces/s2":
        del fake.spaces["s2"]
    else:
        fake.spaces["s2"]["revision"] = "r2"
    fake.fail[path] = status
    with pytest.raises(error):
        await delta(fake, cursor, both)
    if path != "/spaces/s2/permissions/aggregate":
        with pytest.raises(error):
            await fake.adapter().find_gone(
                items=missing("s2:p9"), provider_source_id=None, decrypted_credential=both
            )


async def test_a_space_that_cannot_be_read_keeps_its_pages() -> None:
    fake = Fake()
    fake.spaces["s2"] = space("s2")
    fake.trees["s2"] = [page("p9")]
    both = credential(sources=["space:s1", "space:s2"])
    _, cursor = await full(fake, both)
    fake.spaces["s2"]["revision"] = "r2"
    fake.fail["/spaces/s2/content/pages"] = 400
    _, gone, last = await delta(fake, cursor, both)
    assert not gone and last.next_cursor["spaces"]["s2"] == cursor["spaces"]["s2"]
    items, _ = await full(fake, both)
    assert sorted(items) == ["s1:p1", "s1:p2"]
    found = await fake.adapter().find_gone(
        items=missing("s2:p9", "s1:p1", "s1:zz", "broken"),
        provider_source_id=None,
        decrypted_credential=both,
    )
    # A full pass does not know whose pages they were: they leave until the list is back.
    assert found == {"s2:p9", "s1:zz", "broken"}


async def test_unread_pages_below_one_page_are_not_taken_for_deleted() -> None:
    fake = Fake()
    fake.spaces["s2"] = space("s2")
    fake.trees["s2"] = [page("p9", pages=[page("p8")])]
    both = credential(sources=["space:s1", "space:s2"])
    _, cursor = await full(fake, both)
    fake.spaces["s2"]["revision"] = "r2"
    fake.trees["s2"] = [page("p9", pages="nonsense")]
    _, gone, _ = await delta(fake, cursor, both)
    assert not gone


async def test_nothing_readable_ends_the_run() -> None:
    fake = Fake()
    fake.fail["/spaces/s1/content/pages"] = httpx.Response(200, json={"pages": "no"})
    with pytest.raises(ConnectorPermissionError, match="any chosen space"):
        await full(fake)


async def test_nothing_chosen_in_an_empty_list_ends_the_run() -> None:
    fake = Fake()
    fake.spaces.clear()
    with pytest.raises(ConnectorPermissionError, match="Nothing was removed"):
        await full(fake, credential(sources=["space:zz"]))


async def test_an_empty_chosen_collection_is_no_error() -> None:
    fake = Fake()
    fake.collections = [{"id": "c1"}]
    items, cursor = await full(fake, credential(sources=["collection:c1"]))
    assert not items and cursor["spaces"] == {}


async def test_many_quiet_spaces_hand_over_to_the_next_call() -> None:
    fake = Fake()
    fake.spaces = {f"s{number:02}": space(f"s{number:02}") for number in range(14)}
    fake.trees = {key: [page("p")] for key in fake.spaces}
    chosen = credential(sources=[f"space:{key}" for key in fake.spaces])
    _, cursor = await full(fake, chosen)
    first = await one_delta(fake, cursor, chosen)
    assert first.has_more and not first.items
    assert len(first.next_cursor["queue"]) == 4
    # A restart, then a space of the queue is not chosen any more.
    rest = await one_delta(fake, first.next_cursor, credential(sources=["space:s00"]))
    assert not rest.has_more


async def test_a_new_space_that_stopped_being_chosen_mid_run_is_passed_over() -> None:
    fake = Fake()
    fake.spaces["s2"] = space("s2")
    both = credential(sources=["space:s1", "space:s2"])
    first = await fake.adapter().list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=both,
        cursor={},
        page_size=50,
    )
    del fake.spaces["s2"]
    second = await fake.adapter().list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=both,
        cursor=first.next_cursor,
        page_size=50,
    )
    assert second.next_cursor["phase"] == "done"
    assert list(second.next_cursor["spaces"]) == ["s1"]


async def test_too_many_pages_end_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.domains.connectors.providers.gitbook.walker.MAX_IDS", 1)
    with pytest.raises(ConnectorPermissionError, match="Choose fewer"):
        await full(Fake())


async def test_a_cursor_of_another_organization_is_not_used() -> None:
    fake = Fake()
    _, cursor = await full(fake)
    for stale in ({}, {**cursor, "org": "other"}):
        assert (await one_delta(fake, stale)).full_pass_needed
    restarted = await fake.adapter().list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=credential(),
        cursor={"phase": "run", "org": "other", "run": "x", "queue": ["gone"]},
        page_size=50,
    )
    assert len(restarted.items) == 2


async def test_download_gives_the_text_with_the_readers_found_then() -> None:
    fake = Fake()
    items, _ = await full(fake)
    adapter = fake.adapter()
    fake.roles["s1"] = [role("bob")]
    found = await adapter.download_file_content(
        provider_item_id="s1:p1",
        mime_type="text/plain",
        decrypted_credential=credential(),
        metadata=items["s1:p1"].metadata,
    )
    assert isinstance(found, Download)
    assert found[0] == b"Page p1\n\nPath: Space s1\n\none\n"
    assert found[1] == "Page p1.txt"
    assert [reader.provider_id for reader in found.access.readers] == ["bob"]
    fake.asked.clear()
    await adapter.download_file_content(
        provider_item_id="s1:p2", mime_type=None, decrypted_credential=credential()
    )
    assert fake.asked == ["/spaces/s1/content/page/p2", "/spaces/s1/permissions/aggregate"]


async def test_download_of_what_is_no_page_any_more() -> None:
    fake = Fake()
    fake.contents["p1"] = page("p1", kind="group")
    for item_id in ("s1:p1", "nonsense", "s1:../x"):
        assert (
            await fake.adapter().download_file_content(
                provider_item_id=item_id, mime_type=None, decrypted_credential=credential()
            )
            is None
        )
    with pytest.raises(ConnectorContentError):
        await fake.adapter().download_file_content(
            provider_item_id="s1:zz", mime_type=None, decrypted_credential=credential()
        )


async def test_download_without_metadata_is_never_public() -> None:
    fake = Fake()
    fake.sites = [
        {"id": "w", "published": True, "visibility": "public", "permissions": {"admin": True}}
    ]
    fake.site_spaces = {"w": [{"draft": False, "space": {"id": "s1"}}]}
    fake.contents["p1"] = page("p1")
    closed = await fake.adapter().download_file_content(
        provider_item_id="s1:p1", mime_type=None, decrypted_credential=credential()
    )
    opened = await fake.adapter().download_file_content(
        provider_item_id="s1:p1",
        mime_type=None,
        decrypted_credential=credential(),
        metadata={"path": "Space s1", "conditional": False},
    )
    assert isinstance(closed, Download) and isinstance(opened, Download)
    assert closed.access.mode is ItemAccessMode.restricted
    assert opened.access.mode is ItemAccessMode.public_in_source


async def test_sources_to_choose_from() -> None:
    fake = Fake()
    fake.collections = [{"id": "c1", "title": "Teams"}]
    everything = await fake.adapter().discover_sources(decrypted_credential=credential())
    assert [s.provider_source_id for s in everything.sources] == ["collection:c1", "space:s1"]
    found = await fake.adapter().discover_sources(decrypted_credential=credential(), query="SPACE")
    assert [s.name for s in found.sources] == ["Space s1"]
    fake.fail["/orgs/o1/collections"] = 403
    spaces = await fake.adapter().discover_sources(decrypted_credential=credential())
    assert [s.source_type for s in spaces.sources] == ["space"]
