"""Aha! connector: full pass, changes, downloads, and what is gone."""

from __future__ import annotations

import pytest

from app.domains.connectors.providers.aha import directory, walker
from app.domains.connectors.providers.aha.registration import REGISTRATION
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess, ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    Download,
    MissingItem,
    default_sync_adapter_registry,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from tests.connector_contract import setup_problems
from tests.test_connector_aha_support import (
    CONNECTION,
    ORG,
    SITE,
    FakeAha,
    arguments,
    credential,
    delta,
    full,
    record,
)

WORKSPACE = ItemAccess.restricted([AccessPrincipal.group("workspace:1")])


def test_registration_and_plugin_are_found() -> None:
    assert default_provider_registry.require("aha") is not None
    adapter = default_sync_adapter_registry.get("aha")
    assert adapter is not None
    assert setup_problems(REGISTRATION, adapter) == []


@pytest.mark.parametrize(
    "bad", ["secure", "www", "acme.evil.test", "a/b", "acme:1", "-acme", "Acme", ""]
)
async def test_the_address_is_one_label_of_aha(bad: str) -> None:
    fake = FakeAha()
    assert REGISTRATION.oauth is not None
    with pytest.raises(ValueError):
        REGISTRATION.oauth.resolve_endpoint(REGISTRATION.oauth.token_endpoint, {"subdomain": bad})
    with pytest.raises(ConnectorPermissionError):
        await full(fake.adapter(), credential(subdomain=bad))
    assert fake.calls == []


@pytest.mark.parametrize(
    "settings",
    [
        {"workspaces": []},
        {"workspaces": "1"},
        {"workspaces": ["x"]},
        {"workspaces": [str(n) for n in range(51)]},
        {"include_ideas": "yes"},
    ],
)
async def test_settings_are_checked(settings: dict) -> None:
    with pytest.raises(ConnectorPermissionError):
        await full(FakeAha().adapter(), credential(**settings))


async def test_contract() -> None:
    await run_adapter_contract_suite(
        FakeAha().adapter(),
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=credential(),
    )


async def test_full_pass_reads_every_kind() -> None:
    fake = FakeAha()
    fake.records = {
        f"{kind}:{n}": record(n)
        for n, kind in enumerate(
            ["release", "initiative", "goal", "epic", "feature", "page", "idea"], start=21
        )
    }
    fake.records["release:21"]["theme"] = {"body": "<p>The theme</p>"}
    items, _ = await full(fake.adapter(), page_size=2)
    assert sorted(items) == sorted(set(fake.records) - {"idea:27"})
    assert items["feature:25"].access == WORKSPACE
    # Who may read a document is not said.
    assert items["page:26"].access == ItemAccess.unknown()
    items, _ = await full(fake.adapter(), credential(include_ideas=True, include_documents=False))
    assert "idea:27" in items and "page:26" not in items


async def test_text_of_a_feature_with_requirements_and_comments() -> None:
    fake = FakeAha()
    feature = fake.records["feature:11"]
    feature.update(
        comments_count=2,
        workflow_status={"name": "In progress"},
        release={"name": "Spring"},
        tags=["b", "a"],
        requirements=[
            {
                "id": "77",
                "name": "Fast",
                "reference_num": "A-11-1",
                "description": {"body": "<ul><li>under <b>one</b> second</li></ul>"},
                "comments_count": 1,
            },
            {"id": "78", "name": "Quiet", "comments_count": 0},
            "broken",
        ],
    )
    later = {"id": "2", "body": "<p>zulu</p>", "created_at": "2026-12-03T00:00:00Z"}
    earlier = {
        "id": "1",
        "body": "<p>alpha</p><script>x()</script><table><tr><td>cell</td></tr></table>",
        "created_at": "2026-12-01T00:00:00Z",
        "user": {"name": "Ann"},
    }
    fake.comments = {"11": [later, earlier], "77": [{"body": "agreed"}]}
    adapter = fake.adapter()
    items, _ = await full(adapter)
    content = await adapter.download_file_content(
        provider_item_id="feature:11",
        mime_type="text/plain",
        decrypted_credential=credential(),
        metadata=items["feature:11"].metadata,
    )
    assert content is not None
    text = content[0].decode()
    assert "Status: In progress" in text and "Tags: a, b" in text
    assert "Requirement A-11-1: Fast" in text and "under one second" in text
    assert "agreed" in text and "x()" not in text and "cell" in text
    assert text.index("alpha") < text.index("zulu")
    assert items["feature:11"].source_url == f"{SITE}/features/A-11"
    again, _ = await full(fake.adapter())
    assert again["feature:11"].content_hash == items["feature:11"].content_hash


async def test_change_edit_and_deletion() -> None:
    fake = FakeAha()
    adapter = fake.adapter()
    before, cursor = await full(adapter)
    fake.records["feature:13"] = record(13)
    fake.records["feature:11"]["comments_count"] = 1
    fake.comments["11"] = [{"body": "new comment", "user": {}}]
    del fake.records["feature:12"]
    items, gone, after, again = await delta(adapter, cursor, page_size=1)
    assert gone == ["feature:12"] and not again and after is not None
    assert items["feature:11"].content_hash != before["feature:11"].content_hash
    assert "feature:13" in items
    _, gone, _, _ = await delta(adapter, after)
    assert gone == []


async def test_a_delta_keeps_what_it_cannot_prove_gone() -> None:
    fake = FakeAha()
    adapter = fake.adapter()
    _, cursor = await full(adapter)
    # Not listed, but still readable: a page boundary moved.
    fake.listed_elsewhere["feature:12"] = "9"
    _, gone, after, _ = await delta(adapter, cursor)
    assert gone == [] and after is not None and "feature:12" in after["known"]
    fake.fail["/products/1/features"] = 403
    _, gone, after, _ = await delta(adapter, after)
    assert gone == [] and after is not None and len(after["known"]) == 2


async def test_many_missing_records_ask_for_a_full_pass() -> None:
    fake = FakeAha()
    fake.records = {f"feature:{n}": record(n) for n in range(100, 125)}
    adapter = fake.adapter()
    _, cursor = await full(adapter)
    fake.records = {}
    _, gone, _, again = await delta(adapter, cursor)
    assert gone == [] and again


async def test_other_settings_start_over() -> None:
    fake = FakeAha()
    adapter = fake.adapter()
    _, cursor = await full(adapter)
    page = await adapter.delta_sync(**arguments(credential(subdomain="other"), cursor, 10))
    assert page.full_pass_needed and page.items == []
    half = await adapter.list_items(**arguments(credential(include_ideas=True), cursor, 10))
    assert half.next_cursor is not None and half.has_more
    done = await adapter.list_items(**arguments(credential(), cursor, 10))
    assert done.items == [] and not done.has_more


async def test_a_delta_can_stop_and_go_on_while_confirming() -> None:
    fake = FakeAha()
    fake.records = {f"feature:{n}": record(n) for n in range(100, 160)}
    adapter = fake.adapter()
    _, cursor = await full(adapter, page_size=50)
    for number in range(100, 119):
        del fake.records[f"feature:{number}"]
    for number in range(119, 125):
        fake.listed_elsewhere[f"feature:{number}"] = "9"
    _, gone, after, again = await delta(adapter, cursor, page_size=50)
    assert len(gone) == 19 and not again
    assert after is not None and len(after["known"]) == 41


async def test_only_chosen_workspaces() -> None:
    fake = FakeAha()
    fake.records = {"epic:1": record(1, ws="5"), "epic:2": record(2)}
    fake.listed_elsewhere["epic:1"] = "1"
    fake.records["feature:3"] = record(3, ws="5")
    fake.listed_elsewhere["feature:3"] = "1"
    unsaid = record(4)
    del unsaid["product_id"]
    fake.records["goal:4"] = unsaid
    fake.listed_elsewhere["goal:4"] = "1"
    items, _ = await full(fake.adapter())
    assert sorted(items) == ["epic:2", "goal:4"]
    assert items["goal:4"].access == ItemAccess.unknown()
    # A feature row names its workspace, so it costs no request.
    assert not any(call.url.path.endswith("/features/3") for call in fake.calls)


@pytest.mark.parametrize("status", [400, 403, 404, 410, 422])
async def test_one_refused_record_or_list_does_not_end_the_run(status: int) -> None:
    fake = FakeAha()
    fake.fail = {"/features/11": status, "/products/1/epics": status}
    items, cursor = await full(fake.adapter())
    assert list(items) == ["feature:12"]
    assert ("feature:11" in cursor.get("known", {})) == (status != 404) or cursor["phase"]


async def test_refused_comments_are_named_in_the_text() -> None:
    fake = FakeAha()
    fake.records["feature:11"]["comments_count"] = 1
    fake.fail["/features/11/comments"] = 403
    adapter = fake.adapter()
    items, _ = await full(adapter)
    content = await adapter.download_file_content(
        provider_item_id="feature:11",
        mime_type=None,
        decrypted_credential=credential(),
        metadata=items["feature:11"].metadata,
    )
    assert content is not None and "could not be read" in content[0].decode()


@pytest.mark.parametrize(
    ("status", "error"),
    [(403, ConnectorPermissionError), (500, ConnectorProviderUnavailableError)],
)
async def test_nothing_readable_or_a_broken_server_ends_the_run(
    status: int, error: type[Exception]
) -> None:
    fake = FakeAha()
    fake.fail = {
        f"/products/1/{kind}s": status
        for kind in ("release", "initiative", "goal", "epic", "feature", "page")
    }
    with pytest.raises(error):
        await full(fake.adapter())


async def test_download_reads_again_when_the_remembered_text_is_older() -> None:
    fake = FakeAha()
    adapter = fake.adapter()
    items, _ = await full(adapter)
    fake.records["feature:11"]["description"] = {"body": "newer"}
    fake.records["feature:11"]["product_id"] = "5"
    again = await adapter.download_file_content(
        provider_item_id="feature:11",
        mime_type=None,
        decrypted_credential=credential(),
        metadata={"hash": "of another listing"},
    )
    assert isinstance(again, Download) and b"newer" in again[0]
    assert again.access == ItemAccess.restricted([AccessPrincipal.group("workspace:5")])
    assert items["feature:11"].content_hash != "of another listing"
    plain = await fake.adapter().download_file_content(
        provider_item_id="feature:12",
        mime_type=None,
        decrypted_credential=credential(connection_scope=None),
    )
    assert isinstance(plain, Download)
    unscoped, _ = await full(fake.adapter(), credential(connection_scope=None))
    assert "feature:12" in unscoped


@pytest.mark.parametrize("status", [403, 404])
async def test_download_of_a_closed_record(status: int) -> None:
    fake = FakeAha()
    fake.fail["/features/11"] = status
    with pytest.raises(ConnectorContentError):
        await fake.adapter().download_file_content(
            provider_item_id="feature:11", mime_type=None, decrypted_credential=credential()
        )


@pytest.mark.parametrize("item_id", ["idea:1", "feature:x", "other:1"])
async def test_download_of_what_is_not_synced(item_id: str) -> None:
    fake = FakeAha()
    assert (
        await fake.adapter().download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=credential()
        )
        is None
    )
    assert fake.calls == []


async def test_what_is_gone() -> None:
    fake = FakeAha()
    fake.records = {
        "feature:1": record(1),
        "feature:3": record(3, ws="5"),
        "feature:4": record(4, ws="2"),
        "feature:5": record(5),
        "feature:8": record(8),
    }
    del fake.records["feature:8"]["product_id"]
    fake.fail["/features/5"] = 403
    here = "acme.aha.io/1"
    missing = [
        MissingItem("feature:1", "issue", here),
        MissingItem("feature:2", "issue", here),  # deleted
        MissingItem("feature:3", "issue", here),  # moved away
        MissingItem("feature:4", "issue", here),  # moved to another chosen one
        MissingItem("feature:5", "issue", here),  # unclear
        MissingItem("feature:6", "issue", "acme.aha.io/7"),  # not chosen any more
        MissingItem("feature:7", "issue", "old.aha.io/1"),  # account connected before
        MissingItem("feature:8", "issue", None),
        MissingItem("idea:9", "issue", here),  # switched off
    ]
    gone = await fake.adapter().find_gone(
        items=missing,
        provider_source_id=None,
        decrypted_credential=credential(workspaces=["1", "2"]),
    )
    assert gone == {f"feature:{n}" for n in (2, 3, 6, 7)} | {"idea:9"}


async def test_the_readers_of_a_workspace() -> None:
    fake = FakeAha()
    adapter = fake.adapter()
    groups = await adapter.fetch_group_members(
        group_ids=["workspace:1", "workspace:2", "other", "workspace:x"],
        decrypted_credential=credential(),
    )
    assert [group.group_id for group in groups] == ["workspace:1", "workspace:2"]
    # The disabled user, the unknown role, and the row without a user give nothing.
    assert groups[0].members == (AccessPrincipal.user("1", "one@acme.example.test"),)
    assert groups[1].members == ()
    assert await adapter.fetch_group_members(group_ids=[], decrypted_credential={}) == []


async def test_long_lists_of_people_are_read_to_the_end(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(directory, "USERS_PER_PAGE", 1)
    fake = FakeAha()
    groups = await fake.adapter().fetch_group_members(
        group_ids=["workspace:1"], decrypted_credential=credential()
    )
    assert [person.provider_id for person in groups[0].members] == ["1"]
    monkeypatch.setattr(directory, "MAX_USER_PAGES", 1)
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.adapter().fetch_group_members(
            group_ids=["workspace:1"], decrypted_credential=credential()
        )


async def test_a_list_of_people_that_cannot_be_read_leaves_groups_out() -> None:
    fake = FakeAha()
    fake.fail["/products/1/users"] = 403
    groups = await fake.adapter().fetch_group_members(
        group_ids=["workspace:1"], decrypted_credential=credential()
    )
    assert groups == []
    fake.fail = {"/users": 403}
    assert (
        await fake.adapter().fetch_group_members(
            group_ids=["workspace:1"], decrypted_credential=credential()
        )
        == []
    )


async def test_workspaces_to_choose_from() -> None:
    fake = FakeAha()
    fake.products = [
        {"id": 1, "name": "Alpha", "url": f"{SITE}/products/A"},
        {"id": 2, "name": "Beta", "url": "https://evil.example.test/"},
        {"id": 3},
        {"name": "no id"},
    ]
    adapter = fake.adapter()
    page = await adapter.discover_sources(decrypted_credential=credential(), page_size=2)
    assert [(s.provider_source_id, s.url) for s in page.sources] == [
        ("1", f"{SITE}/products/A"),
        ("2", None),
    ]
    assert page.next_cursor == "2"
    rest = await adapter.discover_sources(
        decrypted_credential=credential(), cursor="2", page_size=2
    )
    assert [s.name for s in rest.sources] == ["Workspace 3"] and rest.next_cursor is None
    found = await adapter.discover_sources(decrypted_credential=credential(), query="BET")
    assert [s.name for s in found.sources] == ["Beta"]


async def test_one_source_of_the_workspaces() -> None:
    fake = FakeAha()
    fake.records["feature:13"] = record(13, ws="2")
    args = arguments(credential(workspaces=["1", "2"]), {}, 10)
    page = await fake.adapter().list_items(**{**args, "provider_source_id": "2"})
    assert [item.provider_item_id for item in page.items] == ["feature:13"]
    assert page.items[0].provider_parent_id == "acme.aha.io/2"


async def test_a_step_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(walker, "STEP_REQUESTS", 3)
    fake = FakeAha()
    fake.records = {f"feature:{n}": record(n) for n in range(10, 22)}
    page = await fake.adapter().list_items(**arguments(credential(), {}, 50))
    assert page.items == [] or len(page.items) < 3
    assert len(fake.calls) <= 4
    items, _ = await full(fake.adapter(), page_size=50)
    assert len(items) == 12


async def test_items_are_closed_to_the_organization() -> None:
    items, _ = await full(FakeAha().adapter())
    assert all(item.access is not None for item in items.values())
    assert all(
        item.access.mode is not ItemAccessMode.public_in_source
        for item in items.values()
        if item.access
    )
