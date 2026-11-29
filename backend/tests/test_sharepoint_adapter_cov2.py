"""Coverage round 2 for the SharePoint/OneDrive adapter (paging edges and delta permissions)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from app.domains.connectors.providers.microsoft_sharepoint_onedrive import adapter as mod
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.adapter import (
    MicrosoftSharePointOneDriveConnectorAdapter,
)
from tests.test_sharepoint_adapter_cov import CRED, GRAPH, _file, _ids, _install


async def test_discover_sites_follows_the_next_link_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _install(
        monkeypatch,
        {
            "/sites": {
                "value": [{"id": "s2", "displayName": "Ops", "webUrl": "https://x/sites/ops"}],
                "@odata.nextLink": f"{GRAPH}/sites?$skiptoken=page3",
            }
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    sites, cursor, more = await adapter.discover_sites(
        access_token="t", cursor={"next_url": f"{GRAPH}/sites?$skiptoken=page2"}
    )
    assert len(sites) == 1
    assert cursor == {"next_url": f"{GRAPH}/sites?$skiptoken=page3"}
    assert more is True
    # the cursor URL is requested verbatim, without the search/top parameters
    assert graph.requests[0].url.params["$skiptoken"] == "page2"
    assert "search" not in graph.requests[0].url.params


async def test_delta_site_scope_reports_remaining_drives_and_completion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(
        monkeypatch,
        {
            "/sites/s1/drives": {"value": [{"id": "d1"}, {"id": "d2"}]},
            "/drives/d1/root/delta": {"value": [_file("f1")]},
            "/drives/d2/root/delta": {"value": [_file("f2")]},
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    kw: dict[str, Any] = {
        **_ids(),
        "provider_source_id": "site:s1",
        "decrypted_credential": CRED,
    }
    first = await adapter.delta_sync(cursor={}, page_size=1, **kw)
    assert [d.provider_item_id for d in first.items] == ["item:d1:f1"]
    assert first.has_more is True
    assert first.next_cursor is not None
    assert first.next_cursor["drive_index"] == 1
    assert first.next_cursor["drive_cursor"] == {}

    second = await adapter.delta_sync(cursor=first.next_cursor, page_size=1, **kw)
    assert [d.provider_item_id for d in second.items] == ["item:d2:f2"]
    assert second.has_more is False
    assert second.next_cursor is None


async def test_full_listing_with_include_deletions_still_ignores_deleted_items(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(
        monkeypatch,
        {
            "/drives/d1/root/delta": {
                "value": [_file("f1"), {"id": "gone", "deleted": {}}],
            }
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    page = await adapter._page_for_scope(
        mod._Scope(kind="drive", drive_id="d1"),
        access_token="t",
        cursor={},
        page_size=10,
        organization_id=uuid4(),
        connection_id=uuid4(),
        external_source_id=None,
        decrypted_credential=CRED,
        include_deletions=True,
    )
    assert [i.provider_item_id for i in page.items] == ["item:d1:f1"]


async def test_delta_sync_imports_permissions_unless_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _install(
        monkeypatch,
        {
            "/drives/d1/root/delta": {"value": [_file("f1"), {"id": "gone", "deleted": {}}]},
            "/drives/d1/items/f1/permissions": {
                "value": [{"id": "p1", "roles": ["read"], "grantedToV2": {"user": {"id": "u"}}}]
            },
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    kw: dict[str, Any] = {
        **_ids(),
        "provider_source_id": "drive:d1",
        "cursor": {},
        "page_size": 10,
    }
    delta = await adapter.delta_sync(decrypted_credential={"access_token": "t"}, **kw)
    live = [d for d in delta.items if not d.is_deleted]
    assert [d.provider_item_id for d in delta.items] == ["item:d1:f1", "item:d1:gone"]
    assert live[0].item is not None
    assert live[0].item.permissions["entries"][0]["id"] == "p1"
    assert any(r.url.path.endswith("/items/f1/permissions") for r in graph.requests)

    graph.requests.clear()
    skipped = await adapter.delta_sync(decrypted_credential=CRED, **kw)
    assert [d.provider_item_id for d in skipped.items] == ["item:d1:f1", "item:d1:gone"]
    assert not any(r.url.path.endswith("/permissions") for r in graph.requests)
