"""HubSpot connector: passes, text, deletions, notes, paging."""

from __future__ import annotations

import json

import pytest

from app.domains.connectors.providers.hubspot.config import read_config
from app.domains.connectors.providers.hubspot.normalizer import (
    normalize_record,
    parse_time,
    plain_text,
    record_url,
)
from app.domains.connectors.providers.hubspot.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.hubspot.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)
from app.models.enums import ExternalItemType
from tests.test_connector_hubspot_fake import (
    CONNECTION,
    CREDENTIAL,
    IDS,
    NOW_MS,
    ORG,
    FakeHubSpot,
    delta_pass,
    full_pass,
    iso,
)


def seeded() -> FakeHubSpot:
    fake = FakeHubSpot()
    fake.definitions = {
        "companies": [
            {
                "name": "industry",
                "label": "Industry",
                "options": [{"value": "IT", "label": "Tech"}],
            },
            {"name": "region", "label": "Sales region"},
            {"name": "secret", "label": "Secret", "dataSensitivity": "sensitive"},
        ],
        "deals": [
            {
                "name": "dealstage",
                "label": "Deal stage",
                "options": [{"value": "s1", "label": "Negotiation"}],
            }
        ],
    }
    fake.put("companies", 1, name="Acme", industry="IT", hubspot_owner_id="7", region="North")
    fake.put("companies", 2, name="Globex", description="<p>Makes <b>things</b></p>")
    fake.put("companies", 3)
    fake.put("deals", 10, dealname="Renewal", dealstage="s1")
    fake.put("tickets", 20, subject="Login fails", content="Cannot sign in")
    fake.note(100, ("companies", 1), "<div>Called them</div>", hubspot_owner_id="7")
    return fake


async def test_full_pass_returns_every_record_over_several_pages() -> None:
    fake = seeded()
    credential = {**CREDENTIAL, "company_properties": ["region"]}

    items, cursor = await full_pass(fake.adapter(), credential, page_size=2)

    assert sorted(items) == ["companies:1", "companies:2", "companies:3", "deals:10", "tickets:20"]
    assert cursor["phase"] == "full" and cursor["started"] == NOW_MS
    acme = items["companies:1"]
    assert acme.title == "Acme"
    assert acme.item_type is ExternalItemType.record
    assert items["tickets:20"].item_type is ExternalItemType.issue
    assert items["companies:3"].title == "Company 3"
    assert acme.source_url == "https://app.hubspot.com/contacts/123/record/0-2/1"
    assert acme.access is not None and acme.access.mode is ItemAccessMode.restricted
    assert str(acme.organization_id) == ORG and str(acme.connection_id) == CONNECTION


async def test_document_text_has_labels_owner_and_notes_and_matches_the_hash() -> None:
    fake = seeded()
    adapter = fake.adapter()
    credential = {**CREDENTIAL, "company_properties": ["region"]}
    items, _ = await full_pass(adapter, credential)

    download = await adapter.download_file_content(
        provider_item_id="companies:1", mime_type=None, decrypted_credential=credential
    )

    assert download is not None
    content, filename, mime = download
    text = content.decode()
    assert filename == "companies-1.txt" and mime == "text/plain"
    assert "Industry: Tech" in text and "Sales region: North" in text
    assert "Owner: Olga Owner" in text
    assert "Olga Owner (" in text and "Called them" in text
    from app.domains.connectors.sdk.content_hash import hash_text

    assert hash_text(text) == items["companies:1"].content_hash
    deal = await adapter.download_file_content(
        provider_item_id="deals:10", mime_type=None, decrypted_credential=credential
    )
    assert deal is not None and "Deal stage: Negotiation" in deal[0].decode()


async def test_repeat_without_changes_gives_the_same_hashes() -> None:
    fake = seeded()
    first, _ = await full_pass(fake.adapter(), CREDENTIAL)
    second, _ = await full_pass(fake.adapter(), CREDENTIAL, page_size=1)

    assert {k: v.content_hash for k, v in first.items()} == {
        k: v.content_hash for k, v in second.items()
    }


async def test_delta_reports_edits_new_records_archived_and_merged_ones() -> None:
    fake = seeded()
    adapter = fake.adapter()
    first, cursor = await full_pass(adapter, CREDENTIAL)
    fake.put("companies", 2, NOW_MS, name="Globex", description="New text")
    fake.put("companies", 4, NOW_MS, name="Initech", hs_merged_object_ids="4;9;")
    fake.put("companies", 5, NOW_MS, name="Umbrella")
    fake.archive("deals", 10, NOW_MS)
    fake.archive("deals", 11, NOW_MS - 10**9)
    fake.archived["tickets"].append({"id": "21"})

    changes, next_cursor = await delta_pass(adapter, CREDENTIAL, cursor, page_size=1)

    upserts = {c.provider_item_id: c.item for c in changes if not c.is_deleted}
    deleted = {c.provider_item_id for c in changes if c.is_deleted}
    assert sorted(upserts) == ["companies:2", "companies:4", "companies:5"]
    assert upserts["companies:2"] is not None
    assert upserts["companies:2"].content_hash != first["companies:2"].content_hash
    assert deleted == {"companies:9", "deals:10", "tickets:21"}
    assert next_cursor == {"phase": "delta", "since": NOW_MS}

    again, _ = await delta_pass(adapter, CREDENTIAL, next_cursor)
    assert {c.provider_item_id for c in again if not c.is_deleted} == set(upserts)


async def test_delta_reads_records_again_when_a_note_changes_or_is_archived() -> None:
    fake = seeded()
    adapter = fake.adapter()
    first, cursor = await full_pass(adapter, CREDENTIAL)
    fake.put("notes", 100, NOW_MS, hs_note_body="Changed", hs_timestamp=iso(NOW_MS))

    changes, cursor = await delta_pass(adapter, CREDENTIAL, cursor)

    changed = [c.item for c in changes if c.provider_item_id == "companies:1" and c.item]
    assert changed and changed[0].content_hash != first["companies:1"].content_hash

    fake.put("notes", 100, hs_note_body="Changed")
    fake.links[("companies", "1")] = []
    fake.archive(
        "notes",
        100,
        NOW_MS,
        associations={"companies": {"results": [{"id": "1"}, {"id": None}]}},
    )
    fake.archive("notes", 101, NOW_MS - 10**9)
    changes, _ = await delta_pass(adapter, CREDENTIAL, cursor)
    assert [c.provider_item_id for c in changes] == ["companies:1"]


async def test_notes_and_objects_can_be_turned_off() -> None:
    fake = seeded()
    credential = {**CREDENTIAL, "include_notes": False, "objects": "companies"}
    adapter = fake.adapter()

    items, cursor = await full_pass(adapter, credential)
    changes, _ = await delta_pass(adapter, credential, cursor)

    assert sorted(items) == ["companies:1", "companies:2", "companies:3"]
    assert changes == []
    assert not any("notes" in r.url.path for r in fake.requests)


async def test_many_notes_are_paged_and_the_newest_are_kept(monkeypatch) -> None:
    from app.domains.connectors.providers.hubspot import records

    fake = seeded()
    for note_id in range(101, 106):
        fake.note(note_id, ("companies", 1), f"note-{note_id}")
    monkeypatch.setattr(records, "MAX_NOTES", 3)

    download = await fake.adapter().download_file_content(
        provider_item_id="companies:1", mime_type=None, decrypted_credential=CREDENTIAL
    )

    assert download is not None
    text = download[0].decode()
    assert "note-105" in text and "note-103" in text and "note-102" not in text


async def test_history_limits_the_full_pass_by_last_change() -> None:
    fake = seeded()
    fake.put("companies", 2, NOW_MS - 90 * 86_400_000, name="Old")

    items, cursor = await full_pass(fake.adapter(), {**CREDENTIAL, "history_months": 1})

    assert "companies:2" not in items and "companies:1" in items
    assert cursor["floor"] == NOW_MS - 30 * 86_400_000


async def test_owner_names_are_listed_when_there_are_many() -> None:
    fake = seeded()
    fake.owners = {str(i): ("Owner", str(i)) for i in range(1, 130)}
    for i in range(1, 9):
        fake.put("companies", i, name=f"C{i}", hubspot_owner_id=str(i + 120))
    fake.put("companies", 9, name="C9", hubspot_owner_id="999")

    items, _ = await full_pass(fake.adapter(), CREDENTIAL)

    download = await fake.adapter().download_file_content(
        provider_item_id="companies:8", mime_type=None, decrypted_credential=CREDENTIAL
    )
    assert download is not None and "Owner: Owner 128" in download[0].decode()
    assert len(items) == 11


async def test_download_of_a_bad_or_gone_record_is_none() -> None:
    fake = seeded()
    adapter = fake.adapter()

    for item_id in ("contacts:1", "companies:1/../2", "companies:", "companies:999"):
        assert (
            await adapter.download_file_content(
                provider_item_id=item_id, mime_type=None, decrypted_credential=CREDENTIAL
            )
            is None
        )


async def test_unknown_or_sensitive_extra_property_stops_the_run() -> None:
    for name in ("nope", "secret"):
        with pytest.raises(ConnectorContentError, match=name):
            await full_pass(seeded().adapter(), {**CREDENTIAL, "company_properties": [name]})


@pytest.mark.parametrize(
    "setting",
    [{"objects": ["contacts"]}, {"history_months": "x"}, {"history_months": 999}],
)
def test_bad_settings_are_errors(setting: dict) -> None:
    with pytest.raises(ConnectorContentError):
        read_config(setting)


async def test_contract_suite_and_registration() -> None:
    fake = seeded()

    await run_adapter_contract_suite(
        fake.adapter(), organization_id=ORG, connection_id=CONNECTION, credential=CREDENTIAL
    )

    assert PROVIDER_KEY == REGISTRATION.key == "hubspot"
    assert ADAPTER is not None
    assert REGISTRATION.oauth is not None
    assert not any(".write" in scope for scope in REGISTRATION.oauth.allowed_scopes)


@pytest.mark.parametrize(
    "payload",
    [
        {"total": 1},
        {"results": [{"id": "1"}]},
        {"results": [], "total": 5},
        {"results": [{"id": "2"}, {"id": "1"}], "total": 2},
        {"results": [{"id": "x"}], "total": 1},
        {"results": ["x"], "total": 1},
    ],
)
async def test_a_broken_search_answer_never_ends_the_pass(payload: dict) -> None:
    import httpx

    fake = seeded()
    fake.overrides["/search"] = httpx.Response(200, json=payload)

    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake.adapter(), CREDENTIAL)


async def test_search_total_beyond_the_page_continues_without_a_next_link() -> None:
    import httpx

    fake = seeded()
    fake.overrides["/companies/search"] = httpx.Response(
        200, json={"total": 20000, "results": [{"id": "1"}]}
    )
    adapter = fake.adapter()
    args = {
        **IDS,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": CREDENTIAL,
        "page_size": 100,
    }
    first = await adapter.list_items(cursor={}, **args)
    page = await adapter.list_items(cursor=first.next_cursor, **args)

    assert page.has_more and page.next_cursor is not None
    assert page.next_cursor["after_id"] == "1"
    past = {**page.next_cursor, "object": 9}
    assert (await adapter.list_items(cursor=past, **args)).has_more is False
    body = json.loads(next(r for r in fake.requests if r.url.path.endswith("search")).content)
    assert "after" not in body


def test_text_and_time_helpers() -> None:
    assert plain_text("<script>x()</script><p>a&amp;b</p><br>c") == "a&b\nc"
    assert parse_time("1800000000000").year == 2027
    assert parse_time("2027-01-01T00:00:00").tzinfo is not None
    assert parse_time("junk").year == 1970
    assert record_url("deals", "1", "evil.example") == "https://app.hubspot.com/"
    assert callable(normalize_record)


async def test_a_long_archived_list_is_followed_to_its_end() -> None:
    fake = seeded()
    adapter = fake.adapter()
    _, cursor = await full_pass(adapter, CREDENTIAL)
    for record_id in range(1000, 1150):
        fake.archive("companies", record_id, NOW_MS)

    changes, _ = await delta_pass(adapter, CREDENTIAL, cursor)

    assert len([c for c in changes if c.is_deleted]) == 150


async def test_an_owner_who_is_gone_is_left_out_of_the_text() -> None:
    fake = seeded()
    fake.put("companies", 1, name="Acme", hubspot_owner_id="999")

    download = await fake.adapter().download_file_content(
        provider_item_id="companies:1", mime_type=None, decrypted_credential=CREDENTIAL
    )

    assert download is not None and "Owner:" not in download[0].decode()


def test_the_provider_is_discovered() -> None:
    from app.domains.connectors.provider_discovery import discover_provider_modules
    from app.domains.connectors.services.provider_registry import default_provider_registry

    assert default_provider_registry.require("hubspot").display_name == "HubSpot"
    assert "hubspot" in [module.PROVIDER_KEY for module in discover_provider_modules("plugin")]


def test_setup_asks_for_nothing_and_access_is_enforced() -> None:
    from app.domains.connectors.services.setup_schema import current_settings, missing_settings
    from tests.connector_contract import setup_problems, shared_state

    assert setup_problems(REGISTRATION, ADAPTER) == []
    assert shared_state(ADAPTER) == []
    assert missing_settings(REGISTRATION, {}) == []
    assert REGISTRATION.reports_access
    assert str(REGISTRATION.app_console_url).startswith("https://")
    defaults = read_config(current_settings(REGISTRATION, {}))
    assert defaults == read_config({})
