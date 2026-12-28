"""Dynamics 365 connector: full pass, changes, texts, and settings."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from app.domains.admin.services.audit_service import sanitize_metadata
from app.domains.connectors.providers.dynamics_365 import client as client_module
from app.domains.connectors.providers.dynamics_365 import reading
from app.domains.connectors.providers.dynamics_365.config import parse_settings
from app.domains.connectors.providers.dynamics_365.normalizer import column_text, parse_time
from app.domains.connectors.providers.dynamics_365.registration import REGISTRATION
from app.domains.connectors.providers.dynamics_365.state import PassState, iso
from app.domains.connectors.providers.dynamics_365.tables import Column
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    Download,
)
from app.domains.connectors.services.provider_adapter import (
    default_sync_adapter_registry as adapters,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from app.domains.connectors.services.setup_schema import current_settings
from tests.connector_contract import setup_problems, shared_state
from tests.connector_simulation.wire import Call
from tests.test_connector_dynamics_365_support import (
    CONNECTION,
    ORG,
    Environment,
    on,
    rows,
)


@pytest.fixture
def env() -> Environment:
    return Environment()


async def test_contract_and_registration(env: Environment) -> None:
    await run_adapter_contract_suite(
        env.adapter, organization_id=ORG, connection_id=CONNECTION, credential=env.credential
    )
    assert default_provider_registry.require("dynamics_365") == REGISTRATION
    assert setup_problems(REGISTRATION, adapters.require("dynamics_365")) == []
    assert shared_state(env.adapter) == []
    # Settings are stored in a column that hides values with a suspicious name.
    defaults = current_settings(REGISTRATION, {})
    assert sanitize_metadata(defaults) == defaults
    assert defaults["record_types"] == ["knowledge"]


# -- full pass ---------------------------------------------------------------------------------


async def test_full_pass_lists_what_is_expected(env: Environment) -> None:
    items, cursor = await env.full()
    expected = env.service.expected
    assert items.keys() == expected.keys()
    assert {name: item.title for name, item in items.items()} == {
        name: want.title for name, want in expected.items()
    }
    # A cursor survives a database and holds no text.
    text = json.dumps(cursor)
    assert "Opening" not in text and "New cup" not in text
    assert PassState.from_cursor(json.loads(text)) == PassState.from_cursor(cursor)
    first = items[env.service.open_article]
    record_id = env.service.open_article.partition(":")[2]
    assert first.source_url == (
        f"https://alpha.crm4.dynamics.com/main.aspx?etn=knowledgearticle"
        f"&pagetype=entityrecord&id={record_id}"
    )
    assert "Language: English" in str(await env.text(env.service.open_article))


async def test_the_default_reads_articles_only() -> None:
    env = Environment(record_types=None, include_notes=None, history_months=None)
    items, _ = await env.full()
    assert {name.partition(":")[0] for name in items} == {"knowledge"}
    asked = {call.path.rpartition("/")[2] for call in env.calls}
    assert not asked & {"incidents", "accounts", "opportunities", "annotations"}


async def test_history(env: Environment) -> None:
    env.settings["history_months"] = 0
    items, _ = await env.full()
    assert "Long ago" in " ".join(item.title for item in items.values())


async def test_notes_belong_to_the_text_only_when_chosen() -> None:
    env = Environment(include_notes=False)
    items, cursor = await env.full()
    assert "New cup sent" not in str(await env.text(env.service.first))
    assert "annotation" not in " ".join(call.path for call in env.calls)
    changes, page = await env.delta(cursor)
    assert not changes and not page.full_pass_needed
    with_notes = (await Environment().full())[0][env.service.first]
    assert with_notes.content_hash != items[env.service.first].content_hash


async def test_secured_columns_are_never_asked_for(env: Environment) -> None:
    account = env.service.rows["account"][0]
    account["websiteurl"] = "https://secret.example.test"
    await env.full()
    assert not any("websiteurl" in call.query.get("$select", "") for call in env.calls)
    text = await env.text(f"account:{account['accountid']}")
    assert text is not None and "secret.example" not in text


async def test_secured_notes_are_left_out(env: Environment) -> None:
    def hide(call: Call) -> httpx.Response | None:
        if "'annotation'" not in call.path:
            return None
        body = env.service.answer(call).json()
        for entry in body["Attributes"]:
            entry["IsSecured"] = entry["LogicalName"] == "notetext"
        return httpx.Response(200, json=body)

    env.replies = [hide]
    items, _ = await env.full()
    assert items and not any(call.path.endswith("annotations") for call in env.calls)


async def test_changes_during_the_listing_come_with_the_next_delta(env: Environment) -> None:
    cursor: dict[str, Any] = {}
    # The first page, the change link of the articles, and their listing.
    for _ in range(3):
        page = await env.adapter.list_items(**env.common(cursor))
        cursor = page.next_cursor or {}
    env.service.delete()
    while page.has_more:
        page = await env.adapter.list_items(**env.common(cursor))
        cursor = page.next_cursor or cursor
    changes, _ = await env.delta(cursor)
    assert changes[env.service.open_article].is_deleted


async def test_a_large_table_is_walked_over_several_pages(
    env: Environment, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reading, "MARK_PAGE", 1)
    monkeypatch.setattr(reading, "MARK_CALLS", 2)
    items, cursor = await env.full()
    assert items.keys() == env.service.expected.keys()
    assert set(cursor["links"]) == {"knowledge", "case", "account"}


async def test_a_table_without_a_change_link_is_read_by_time(env: Environment) -> None:
    def no_link(call: Call) -> httpx.Response | None:
        if "track-changes" not in call.headers.get("prefer", ""):
            return None
        body = env.service.answer(call).json()
        body.pop("@odata.deltaLink", None)
        return httpx.Response(200, json=body)

    env.replies = [no_link]
    _, cursor = await env.full()
    assert cursor["links"] == {}
    env.service.edit()
    changes, _ = await env.delta(cursor)
    assert "Ten to four" in str(await _reread(env, env.service.open_article))
    assert changes[env.service.open_article].item is not None


async def _reread(env: Environment, item_id: str) -> str | None:
    env.forget()
    return await env.text(item_id)


async def test_the_same_page_again_ends_the_run(env: Environment) -> None:
    env.service.paging.quirk = "endless"
    with pytest.raises(ConnectorProviderUnavailableError, match="same page"):
        await env.full(page_size=2)


async def test_changed_settings_start_the_pass_again(env: Environment) -> None:
    page = await env.adapter.list_items(**env.common({}))
    env.settings["record_types"] = ["knowledge"]
    page = await env.adapter.list_items(**env.common(page.next_cursor or {}))
    assert page.next_cursor is not None
    assert set(page.next_cursor["plans"]) == {"knowledge"}


# -- changes -------------------------------------------------------------------------------------


async def test_quiet_delta_and_its_cursor(env: Environment) -> None:
    _, cursor = await env.full()
    changes, page = await env.delta(cursor)
    assert (changes, page.full_pass_needed) == ({}, False)
    assert page.next_cursor is not None
    changes, page = await env.delta(page.next_cursor)
    assert (changes, page.full_pass_needed) == ({}, False)


async def test_a_note_brings_its_record_and_deletes_nothing(env: Environment) -> None:
    _, cursor = await env.full()
    before = datetime.now(UTC)
    env.service._note("incident", env.service.second, "a new note")
    # A note on a case that is older than the history.
    old = next(row for row in env.service.rows["incident"] if row["title"] == "Long ago")
    env.service.expected[f"case:{old['incidentid']}"] = env.service.expected[env.service.first]
    env.service._note("incident", f"case:{old['incidentid']}", "late")
    changes, _ = await env.delta(cursor, page_size=1)
    assert set(changes) == {env.service.second}
    item = changes[env.service.second].item
    assert item is not None and item.updated_at is not None
    assert item.updated_at >= before - timedelta(seconds=2)


async def test_strange_notes_are_passed_over(env: Environment) -> None:
    _, cursor = await env.full()
    env.service._note("incident", env.service.first, "x")
    note = env.service.rows["annotation"][-1]
    env.replies = [
        lambda call: (
            rows({**note, "objecttypecode": "contact"}, {**note, "_objectid_value": None})()
            if "objecttypecode" in call.query.get("$filter", "")
            else None
        )
    ]
    changes, _ = await env.delta(cursor)
    assert changes == {}


async def test_unpublished_and_deleted_records_go(env: Environment) -> None:
    _, cursor = await env.full()
    env.service.move()
    env.service.delete()
    changes, _ = await env.delta(cursor)
    gone = {name for name, change in changes.items() if change.is_deleted}
    # The last one was never ours; removing it changes nothing.
    assert gone == {
        env.service.open_article,
        env.service.second_article,
        env.service.second,
        f"knowledge:{env.service.guid(999)}",
    }


async def test_many_changes_are_read_over_several_pages(env: Environment) -> None:
    _, cursor = await env.full()
    for number in range(5):
        env.service.add_item(f"New {number}", "text")
    first = await env.adapter.delta_sync(**env.common(cursor, 2))
    assert len(first.items) == 2 and first.has_more
    env.forget()
    changes, _ = await env.delta(first.next_cursor or {}, page_size=2)
    assert len(changes) == 3


async def test_too_much_missing_removes_nothing(env: Environment) -> None:
    for number in range(20):
        env.service.add_item(f"New {number}", "text")
    _, cursor = await env.full()
    for row in list(env.service.rows["knowledgearticle"]):
        env.service.rows["knowledgearticle"].remove(row)
        env.service._changed("knowledgearticle", row, deleted=True)
    changes, page = await env.delta(cursor)
    assert page.full_pass_needed and page.next_cursor is None
    assert not any(change.is_deleted for change in changes.values())


@pytest.mark.parametrize("status", [400, 404, 410])
async def test_an_ended_change_link_asks_for_a_full_pass(env: Environment, status: int) -> None:
    _, cursor = await env.full()
    env.replies = [
        lambda call: httpx.Response(status, json={}) if "$deltatoken" in call.query else None
    ]
    changes, page = await env.delta(cursor)
    assert page.full_pass_needed and not changes


async def test_changes_without_an_end_ask_for_a_full_pass(env: Environment) -> None:
    _, cursor = await env.full()
    env.replies = [lambda call: rows()() if "$deltatoken" in call.query else None]
    _, page = await env.delta(cursor)
    assert page.full_pass_needed


def _aged(cursor: dict[str, Any], **values: Any) -> dict[str, Any]:
    state = PassState.from_cursor(cursor)
    assert state is not None
    return replace(state, **values).to_cursor()


async def test_when_changes_are_not_enough(env: Environment) -> None:
    _, cursor = await env.full()
    now = datetime.now(UTC)
    changes, page = await env.delta(_aged(cursor, listed_at=iso(now - timedelta(hours=25))))
    # A day later: the changes count, and the next run lists everything.
    assert page.full_pass_needed and page.next_cursor is not None
    for useless in (
        {},
        {"v": 99},
        _aged(cursor, started_at=iso(now - timedelta(days=7))),
        _aged(cursor, tasks=(("list", "case"),)),
        _aged(cursor, signature="other"),
        _aged(cursor, plans={}),
    ):
        changes, page = await env.delta(useless)
        assert page.full_pass_needed and page.next_cursor is None and not changes


async def test_settings_changed_in_the_middle_of_changes(env: Environment) -> None:
    _, cursor = await env.full()
    page = await env.adapter.delta_sync(**env.common(cursor))
    env.settings["history_months"] = 3
    page = await env.adapter.delta_sync(**env.common(page.next_cursor or {}))
    assert page.full_pass_needed


# -- texts ---------------------------------------------------------------------------------------


async def test_text_from_the_page_and_read_again(env: Environment) -> None:
    items, _ = await env.full()
    item_id = env.service.first
    kept = await env.text(item_id)
    env.forget()
    found = await env.adapter.download_file_content(
        provider_item_id=item_id, mime_type=None, decrypted_credential=env.credential
    )
    assert isinstance(found, Download)
    assert found.access == items[item_id].access
    assert kept == found[0].decode()
    assert kept is not None and "New cup sent alpha" in kept and "Status: In Progress" in kept


async def test_what_is_gone_or_not_ours_has_no_text(env: Environment) -> None:
    env.service.delete()
    assert await env.text(env.service.open_article) is None
    with pytest.raises(ConnectorContentError, match="not part"):
        await env.text("contact:1")
    with pytest.raises(ConnectorProviderUnavailableError, match="valid id"):
        await env.text("case:1 or 1 eq 1")


async def test_large_answers_are_asked_for_in_halves(
    env: Environment, monkeypatch: pytest.MonkeyPatch
) -> None:
    whole, _ = await env.full()
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 12_000)
    row = env.service._row("knowledgearticle", env.service.open_article)
    row["content"] = "<p>" + "long " * 4000 + "</p>"
    env.forget()
    items, _ = await env.full()
    assert items.keys() == whole.keys()
    text = await env.text(env.service.open_article)
    assert text is not None and "too large to sync" in text and "Opening hours" in text
    env.replies = [on("/knowledgearticles", rows({"content": "x" * 13_000}))]
    env.forget()
    with pytest.raises(ConnectorContentError, match="too large"):
        await env.text(env.service.open_article)


async def test_more_notes_than_one_record_may_bring(
    env: Environment, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reading, "NOTES_PER_PAGE", 1)
    monkeypatch.setattr(reading, "MAX_NOTE_PAGES", 2)
    for number in range(3):
        env.service._note("incident", env.service.first, f"note {number}")
    await env.full()
    env.forget()
    text = await env.text(env.service.first)
    assert text is not None
    assert "note 0" in text and "note 2" not in text and "not included" in text
    env.forget()
    other = await env.text(env.service.second)
    assert other is not None and "not included" not in other


async def test_a_row_nobody_asked_for_is_ignored(env: Environment) -> None:
    first, second = (
        env.service._row("incident", i) for i in (env.service.first, env.service.second)
    )
    env.replies = [on("/incidents", rows(first, second)), on("/annotations", rows())]
    text = await env.text(env.service.first)
    assert text is not None and "Broken cup" in text


def test_column_text() -> None:
    plain, rich = Column("c", "C"), Column("c", "C", rich=True)
    assert column_text(plain, {}) is None
    assert column_text(plain, {"c": ""}) is None
    assert column_text(plain, {"c": 5}) == "5"
    assert column_text(rich, {"c": "if a < b and c > d"}) == "if a < b and c > d"
    html = "<style>x</style><ul><li>One</li></ul><table><tr><td>A</td></tr></table>"
    assert column_text(rich, {"c": html}) == "- One\nA"


def test_parse_time() -> None:
    assert parse_time("2026-01-02T03:04:05").tzinfo is UTC
    with pytest.raises(ConnectorProviderUnavailableError, match="time"):
        parse_time(None)


async def test_a_record_without_any_name_and_owner(env: Environment) -> None:
    env.service.add_odd()
    env.service.add_sparse()
    items, _ = await env.full()
    assert {i.title for i in items.values() if i.access == ItemAccess.unknown()} == {
        "Ownerless alpha"
    }


# -- settings --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "error", "text"),
    [
        ({"environment": "acme.example.com"}, ConnectorPermissionError, "address"),
        ({"environment": "acme.crm4.dynamics.com.evil.test"}, ConnectorPermissionError, "address"),
        ({"environment": "a.b.crm4.dynamics.com"}, ConnectorPermissionError, "address"),
        ({"environment": "http://acme.crm4.dynamics.com"}, ConnectorPermissionError, "address"),
        ({"environment": "acme.crm.dynamics.cn"}, ConnectorPermissionError, "clouds"),
        ({"environment": "acme.crm.microsoftdynamics.us"}, ConnectorPermissionError, "clouds"),
        ({"environment": "acme.crm10.dynamics.com"}, ConnectorPermissionError, "address"),
        ({"tenant_id": "common"}, ConnectorAuthError, "tenant"),
        ({"client_id": ""}, ConnectorAuthError, "client"),
        ({"client_secret": "a b"}, ConnectorAuthError, "secret"),
    ],
)
def test_sign_in_values_are_checked(
    env: Environment, change: dict[str, str], error: type[Exception], text: str
) -> None:
    fields = {**env.service.key_fields(), **change}
    with pytest.raises(error, match=text) as caught:
        parse_settings({"service_account_json": fields})
    assert "example" not in str(caught.value) and "a b" not in str(caught.value)


@pytest.mark.parametrize(
    "given",
    ["ACME.crm4.dynamics.com", "https://acme.crm4.dynamics.com/", "acme.crm4.dynamics.com"],
)
def test_the_address_as_people_copy_it(env: Environment, given: str) -> None:
    fields = {**env.service.key_fields(), "environment": given}
    settings = parse_settings({"service_account_json": fields})
    assert settings.sign_in.origin == "https://acme.crm4.dynamics.com"
    assert fields["client_secret"] not in repr(settings)


@pytest.mark.parametrize(
    "change",
    [
        {"record_types": []},
        {"record_types": "case"},
        {"record_types": ["contact"]},
        {"include_notes": "yes"},
        {"trust_user_emails": 1},
        {"history_months": -1},
        {"history_months": True},
        {"history_months": 121},
    ],
)
def test_settings_are_checked(env: Environment, change: dict[str, Any]) -> None:
    with pytest.raises(ConnectorPermissionError):
        parse_settings({**env.credential, **change})


def test_no_sign_in_at_all() -> None:
    with pytest.raises(ConnectorPermissionError):
        parse_settings({})
