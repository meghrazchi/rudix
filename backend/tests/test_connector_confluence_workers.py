"""Confluence: a run can go on in another worker, which still remembers the run before it."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.confluence.adapter import ConfluenceConnectorAdapter
from app.domains.connectors.providers.confluence.client import ACCESS_SCOPES
from app.domains.connectors.services.provider_adapter import download_item
from tests.test_connector_confluence_access import CLOUD, Site, limits
from tests.test_drive_confluence_adapters_cov import _install, confluence

GROUP = f"{CLOUD}:space:5"
CREDENTIAL = {
    "access_token": "x",
    "cloud_id": CLOUD,
    "scopes": [*ACCESS_SCOPES, "search:confluence"],
    "connection_scope": "org:connection",
}


class Searched(Site):
    """With a search that has one page of Confluence on each of its pages."""

    def __init__(self) -> None:
        super().__init__()
        self.write("Old plans", 1)
        self.answers["api/v2/spaces/5/permissions"][0]["principal"]["id"] = "bob"

    def write(self, text: str, version: int) -> None:
        entry = {
            "id": "7",
            "title": "Plans",
            "space": {"id": 5},
            "ancestors": [],
            "version": {"number": version, "when": f"2026-12-0{version}T10:00:00Z"},
            "body": {"storage": {"value": f"<p>{text}</p>"}},
            **limits(),
        }
        self.answers["rest/api/content/search"] = {
            "results": [entry],
            "_links": {"next": "/rest/api/content/search?cursor=c2"},
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("content/search") and (
            "cursor" in request.url.params or request.url.params["limit"] == "1"
        ):
            results = self.answers["rest/api/content/search"]["results"]
            return httpx.Response(200, json={"results": results})
        return super().__call__(request)


async def _list(adapter: ConfluenceConnectorAdapter, cursor: dict[str, Any]) -> Any:
    return await adapter.list_items(
        organization_id=str(uuid4()),
        connection_id=str(uuid4()),
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=CREDENTIAL,
        cursor=cursor,
        page_size=10,
    )


async def _members(adapter: ConfluenceConnectorAdapter) -> set[str]:
    [group] = await adapter.fetch_group_members(group_ids=[GROUP], decrypted_credential=CREDENTIAL)
    return {member.provider_id for member in group.members}


async def test_members_are_read_anew_in_a_run_from_another_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    site = Searched()
    _install(monkeypatch, confluence, site)
    first, second = ConfluenceConnectorAdapter(), ConfluenceConnectorAdapter()
    await _list(first, {})
    assert await _members(first) == {"ann", "bob"}

    site.answers["rest/api/group/g1/membersByGroupId"].pop(0)
    page = await _list(second, {})
    await _list(first, page.next_cursor)
    assert await _members(first) == {"bob"}


async def test_members_are_read_once_within_a_run(monkeypatch: pytest.MonkeyPatch) -> None:
    site = Searched()
    _install(monkeypatch, confluence, site)
    adapter = ConfluenceConnectorAdapter()
    page = await _list(adapter, {})
    await _members(adapter)
    page = await _list(adapter, page.next_cursor)
    await _members(adapter)
    assert site.calls.count("rest/api/group/g1/membersByGroupId") == 1


async def test_a_remembered_text_is_used_only_for_its_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    site = Searched()
    seen = _install(monkeypatch, confluence, site)
    first, second = ConfluenceConnectorAdapter(), ConfluenceConnectorAdapter()
    await _list(first, {})
    site.write("New plans", 2)
    [item] = (await _list(second, {})).items
    # The run goes on in the first worker, which has the text from before.
    found = await download_item(first, item, CREDENTIAL)
    assert found is not None and found[0] == b"New plans"
    before = len(seen)
    found = await download_item(second, item, CREDENTIAL)
    assert found is not None and found[0] == b"New plans"
    assert len(seen) == before
