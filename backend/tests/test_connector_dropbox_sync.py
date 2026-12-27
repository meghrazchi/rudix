"""Full pass, changes, deletions, moves, resets, and cursors."""

from __future__ import annotations

import json

import pytest

from app.domains.connectors.providers.dropbox import walker as walker_module
from app.domains.connectors.providers.dropbox.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.dropbox.registration import REGISTRATION
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)
from app.models.enums import ExternalItemType
from tests.test_connector_dropbox_fake import (
    CONNECTION,
    ORG,
    FakeDropbox,
    credential,
    deleted,
    delta,
    delta_run,
    error,
    file,
    folder,
    full_pass,
    removed,
    upserted,
)

pytestmark = pytest.mark.asyncio


def library() -> FakeDropbox:
    fake = FakeDropbox()
    fake.listings["/docs"] = {
        "entries": [folder("/Docs/Sub", "id:sub"), file("/Docs/a.pdf", "id:a")],
        "cursor": "c1",
        "has_more": True,
    }
    fake.pages["c1"] = {
        "entries": [file("/Docs/Sub/b.txt", "id:b"), file("/Docs/Sub/c.docx", "id:c")],
        "cursor": "c2",
        "has_more": False,
    }
    return fake


async def test_registration_matches_the_plugin() -> None:
    assert REGISTRATION.key == PROVIDER_KEY == "dropbox"
    assert ADAPTER is not None
    assert REGISTRATION.oauth is not None
    assert REGISTRATION.oauth.additional_authorization_params == {"token_access_type": "offline"}
    assert not any(s.endswith(".write") for s in REGISTRATION.oauth.allowed_scopes)


async def test_contract_suite() -> None:
    await run_adapter_contract_suite(
        library().adapter(),
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=credential(),
    )


async def test_full_pass_reads_every_page_and_keeps_every_folder_cursor() -> None:
    fake = library()
    items, cursor = await full_pass(fake.adapter(), credential())

    assert [i.provider_item_id for i in items] == ["id:sub", "id:a", "id:b", "id:c"]
    assert items[0].item_type is ExternalItemType.folder
    assert items[1].item_type is ExternalItemType.cloud_file
    assert items[1].mime_type == "application/pdf"
    assert items[1].source_url == "https://www.dropbox.com/home/Docs/a.pdf"
    listing = next(r for r in fake.requests if r.url.path.endswith("list_folder"))
    assert json.loads(listing.content)["recursive"] is True
    assert "docs" not in json.dumps(cursor).lower() and "a.pdf" not in json.dumps(cursor)
    assert cursor["cursors"] == ["c2"] and cursor["done"] and not cursor["stale"]


async def test_no_change_then_edit_and_addition() -> None:
    fake = library()
    adapter = fake.adapter()
    items, cursor = await full_pass(adapter, credential())

    changes, cursor, full = await delta_run(adapter, credential(), cursor)
    assert changes == [] and not full
    again, _ = await full_pass(adapter, credential())
    assert [i.content_hash for i in again] == [i.content_hash for i in items]

    fake.pages["c2"] = [
        file("/Docs/a.pdf", "id:a", rev="r2", content_hash="h2"),
        file("/Docs/new.txt", "id:new"),
    ]
    changes, _, full = await delta_run(adapter, credential(), cursor)
    assert upserted(changes) == ["id:a", "id:new"] and not full
    edited = next(c.item for c in changes if c.provider_item_id == "id:a")
    assert edited is not None and edited.content_hash != items[1].content_hash


async def test_deleted_folder_asks_for_a_full_pass_that_no_longer_sees_it() -> None:
    fake = library()
    adapter = fake.adapter()
    _, cursor = await full_pass(adapter, credential())

    fake.pages["c2"] = [deleted("/Docs/Sub")]
    changes, _, full = await delta_run(adapter, credential(), cursor)
    assert changes == [] and full

    fake.listings["/docs"] = [file("/Docs/a.pdf", "id:a")]
    items, cursor = await full_pass(adapter, credential())
    assert [i.provider_item_id for i in items] == ["id:a"]
    fake.pages["end:/docs"] = []
    _, _, full = await delta_run(adapter, credential(), cursor)
    assert not full


async def test_moves_and_renames_keep_the_id() -> None:
    fake = library()
    adapter = fake.adapter()
    _, cursor = await full_pass(adapter, credential())

    fake.pages["c2"] = {"entries": [deleted("/Docs/Sub/b.txt")], "cursor": "d1", "has_more": True}
    fake.pages["d1"] = [file("/Docs/renamed.txt", "id:b")]
    changes, _, full = await delta_run(adapter, credential(), cursor)

    assert upserted(changes) == ["id:b"] and removed(changes) == [] and full


async def test_a_file_that_is_no_longer_eligible_is_removed_at_once() -> None:
    fake = library()
    adapter = fake.adapter()
    cred = credential(max_file_size_mb=1)
    _, cursor = await full_pass(adapter, cred)

    fake.pages["c2"] = [
        file("/Docs/a.exe", "id:a"),
        file("/Docs/Sub/b.txt", "id:b", size=2 * 1024 * 1024),
    ]
    changes, _, full = await delta_run(adapter, cred, cursor)
    assert removed(changes) == ["id:a", "id:b"] and not full


@pytest.mark.parametrize(
    "entry",
    [
        file("/Docs/x.exe", "id:x"),
        file("/Docs/noextension", "id:x"),
        file("/Docs/big.pdf", "id:x", size=30 * 1024 * 1024),
        file("/Docs/empty.pdf", "id:x", size=0),
        file("/Docs/paper.pdf", "id:x", is_downloadable=False),
        file("/Docs/link.pdf", "id:x", symlink_info={"target": "elsewhere"}),
    ],
)
async def test_ineligible_files_are_not_sent(entry: dict) -> None:
    fake = FakeDropbox()
    fake.listings["/docs"] = [entry]
    items, _ = await full_pass(fake.adapter(), credential())
    assert items == []


async def test_cursor_reset_lists_again_and_asks_for_a_full_pass() -> None:
    fake = library()
    adapter = fake.adapter()
    _, cursor = await full_pass(adapter, credential())

    fake.pages["c2"] = error("reset/..")
    fake.listings["/docs"] = [file("/Docs/a.pdf", "id:a")]
    changes, cursor, full = await delta_run(adapter, credential(), cursor)

    assert upserted(changes) == ["id:a"] and full
    assert cursor["cursors"] == ["end:/docs"]


async def test_reset_during_a_full_pass_asks_for_another_one() -> None:
    fake = library()
    adapter = fake.adapter()

    def reset_once(request: object) -> object:
        del fake.overrides["files/list_folder/continue"]
        fake.listings["/docs"] = [file("/Docs/a.pdf", "id:a")]
        return error("reset/")

    fake.overrides["files/list_folder/continue"] = reset_once
    items, cursor = await full_pass(adapter, credential())
    assert {i.provider_item_id for i in items} == {"id:sub", "id:a"}

    _, _, full = await delta_run(adapter, credential(), cursor)
    assert full


async def test_endless_resets_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(walker_module, "_MAX_RESETS", 1)
    fake = library()
    fake.pages["c1"] = error("reset/")
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake.adapter(), credential())


async def test_a_folder_that_is_gone_is_empty_and_comes_back() -> None:
    fake = library()
    adapter = fake.adapter()
    _, cursor = await full_pass(adapter, credential())
    del fake.listings["/docs"]

    fake.pages["c2"] = error("path/not_found/")
    changes, cursor, full = await delta_run(adapter, credential(), cursor)
    assert changes == [] and full and cursor["cursors"] == [None]

    items, cursor = await full_pass(adapter, credential())
    assert items == []
    # Still missing: no further full passes are asked for.
    _, cursor, full = await delta_run(adapter, credential(), cursor)
    assert not full

    fake.listings["/docs"] = [file("/Docs/z.pdf", "id:z")]
    changes, _ = await delta(adapter, credential(), cursor)
    assert upserted(changes) == ["id:z"]


async def test_other_listing_errors_are_not_swallowed() -> None:
    fake = library()
    fake.listings["/docs"] = error("path/restricted_content/")
    with pytest.raises(ConnectorPermissionError):
        await full_pass(fake.adapter(), credential())


async def test_changed_settings_list_again_and_ask_for_a_full_pass() -> None:
    fake = library()
    fake.listings["/other"] = [file("/Other/o.pdf", "id:o")]
    adapter = fake.adapter()
    _, cursor = await full_pass(adapter, credential())

    changes, _, full = await delta_run(adapter, credential(folders=["/Other"]), cursor)

    assert upserted(changes) == ["id:o"] and full


async def test_settings_changed_in_the_middle_of_a_run_restart_it() -> None:
    fake = library()
    fake.listings["/other"] = []
    adapter = fake.adapter()
    first = await adapter.list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=credential(),
        cursor={},
        page_size=100,
    )
    for call in (adapter.list_items, adapter.delta_sync):
        page = await call(
            organization_id=ORG,
            connection_id=CONNECTION,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=credential(folders=["/Other"]),
            cursor=first.next_cursor or {},
            page_size=100,
        )
        assert page.next_cursor is not None


async def test_delta_without_a_usable_cursor_reads_everything_then_asks_for_a_full_pass() -> None:
    changes, _, full = await delta_run(library().adapter(), credential(), {"token": "old"})
    assert upserted(changes) == ["id:a", "id:b", "id:c", "id:sub"] and full


async def test_two_folders_and_a_selected_source() -> None:
    fake = library()
    fake.listings["id:picked"] = [file("/Picked/p.pdf", "id:p")]
    fake.listings["/more"] = [file("/More/m.pdf", "id:m")]
    adapter = fake.adapter()

    items, cursor = await full_pass(adapter, credential(folders=["/More", "/Docs"]))
    assert len(items) == 5 and cursor["cursors"] == ["c2", "end:/more"]

    items, _ = await full_pass(adapter, credential(), source="id:picked")
    assert [i.provider_item_id for i in items] == ["id:p"]


@pytest.mark.parametrize(
    "answer",
    [
        {"cursor": "x", "has_more": False},
        {"entries": [], "has_more": False},
        {"entries": [], "cursor": "x"},
        {"entries": [{".tag": "file"}], "cursor": "x", "has_more": False},
        {
            "entries": [{".tag": "other", "id": "i", "path_lower": "/a"}],
            "cursor": "x",
            "has_more": False,
        },
    ],
)
async def test_incomplete_pages_raise(answer: dict) -> None:
    fake = FakeDropbox()
    fake.listings["/docs"] = answer
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake.adapter(), credential())


async def test_repeated_page_cursor_raises() -> None:
    fake = library()
    fake.pages["c1"] = {"entries": [], "cursor": "c1", "has_more": True}
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake.adapter(), credential())
