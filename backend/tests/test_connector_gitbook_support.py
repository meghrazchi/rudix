"""A small GitBook answered through ``httpx.MockTransport``, for the adapter tests."""

from __future__ import annotations

from typing import Any

import httpx

from app.domains.connectors.providers.gitbook.adapter import GitBookConnectorAdapter
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import DeltaPage

ORG = "11111111-1111-1111-1111-111111111111"
CONNECTION = "22222222-2222-2222-2222-222222222222"
APP = "https://app.gitbook.com/o/o1"


def credential(**values: Any) -> dict[str, Any]:
    return {
        "api_token": "placeholder-token",
        "connection_scope": "org:connection",
        "sources": ["space:s1"],
        **values,
    }


def page(page_id: str, title: str = "", kind: str = "document", **values: Any) -> dict[str, Any]:
    return {
        "id": page_id,
        "type": kind,
        "title": title or f"Page {page_id}",
        "updatedAt": "2026-01-02T03:04:05Z",
        "urls": {"app": f"{APP}/s/s1/{page_id}"},
        "pages": [],
        **values,
    }


def space(space_id: str, **values: Any) -> dict[str, Any]:
    return {
        "id": space_id,
        "title": f"Space {space_id}",
        "organization": "o1",
        "revision": "r1",
        "urls": {"app": f"{APP}/s/{space_id}/"},
        **values,
    }


def member(name: str, disabled: Any = False) -> dict[str, Any]:
    return {"disabled": disabled, "user": {"id": name, "email": f"{name}@example.test"}}


def role(name: str, permission: str = "read") -> dict[str, Any]:
    return {"permission": permission, "user": {"id": name}}


class Fake:
    def __init__(self) -> None:
        self.orgs: list[dict[str, Any]] = [{"id": "o1"}]
        self.spaces: dict[str, dict[str, Any]] = {"s1": space("s1")}
        self.collections: list[dict[str, Any]] = []
        self.members = [member("ann"), member("bob"), member("off", "admin")]
        self.roles: dict[str, list[dict[str, Any]]] = {"s1": [role("ann"), role("off")]}
        self.trees: dict[str, Any] = {"s1": [page("p1"), page("p2")]}
        self.contents: dict[str, dict[str, Any]] = {
            "p1": page("p1", markdown="one"),
            "p2": page("p2", markdown="two"),
        }
        self.sites: list[dict[str, Any]] = []
        self.site_spaces: dict[str, list[dict[str, Any]]] = {}
        self.structures: dict[str, dict[str, Any]] = {}
        # path without /v1 -> status, or an answer
        self.fail: dict[str, int | httpx.Response] = {}
        self.asked: list[str] = []

    def adapter(self) -> GitBookConnectorAdapter:
        return GitBookConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.host == "api.gitbook.com"
        path = request.url.path.removeprefix("/v1")
        self.asked.append(path)
        found = self.fail.get(path)
        if isinstance(found, int):
            return httpx.Response(found, json={})
        if found is not None:
            return found
        parts = path.strip("/").split("/")
        if parts == ["orgs"]:
            return self.listed(self.orgs)
        if parts[0] == "orgs":
            if parts[2] == "spaces":
                return self.listed(list(self.spaces.values()))
            if parts[2] == "collections":
                return self.listed(self.collections)
            if parts[2] == "members":
                return self.listed(self.members)
            if len(parts) == 3:
                return self.listed(self.sites)
            structure = self.structures.get(parts[3])
            if structure is None:
                entries = self.site_spaces.get(parts[3], [])
                structure = {"type": "siteSpaces", "structure": entries}
            return httpx.Response(200, json=structure)
        space_id = parts[1]
        if len(parts) == 2:
            record = self.spaces.get(space_id)
            return httpx.Response(200 if record else 404, json=record or {})
        if parts[2] == "permissions":
            return self.listed(self.roles.get(space_id, []))
        if parts[-1] == "pages":
            return httpx.Response(200, json={"pages": self.trees.get(space_id, [])})
        record = self.contents.get(parts[-1])
        return httpx.Response(200 if record else 404, json=record or {})

    @staticmethod
    def listed(rows: list[Any]) -> httpx.Response:
        return httpx.Response(200, json={"items": rows})


async def full(
    fake: Fake,
    cred: dict[str, Any] | None = None,
    *,
    size: int = 50,
    adapter: GitBookConnectorAdapter | None = None,
    source: str | None = None,
) -> tuple[dict[str, NormalizedExternalItem], dict[str, Any]]:
    adapter = adapter or fake.adapter()
    items: dict[str, NormalizedExternalItem] = {}
    cursor: dict[str, Any] = {}
    for _ in range(100):
        found = await adapter.list_items(
            organization_id=ORG,
            connection_id=CONNECTION,
            external_source_id=CONNECTION,
            provider_source_id=source,
            decrypted_credential=cred or credential(),
            cursor=cursor,
            page_size=size,
        )
        items.update({item.provider_item_id: item for item in found.items})
        if not found.has_more:
            return items, cursor
        assert found.next_cursor is not None
        cursor = found.next_cursor
    raise AssertionError("the full pass does not end")


async def one_delta(
    fake: Fake,
    cursor: dict[str, Any],
    cred: dict[str, Any] | None = None,
    *,
    size: int = 50,
    adapter: GitBookConnectorAdapter | None = None,
) -> DeltaPage:
    return await (adapter or fake.adapter()).delta_sync(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=cred or credential(),
        cursor=cursor,
        page_size=size,
    )


async def delta(
    fake: Fake, cursor: dict[str, Any], cred: dict[str, Any] | None = None, *, size: int = 50
) -> tuple[dict[str, NormalizedExternalItem], set[str], DeltaPage]:
    """Every page of a delta: the items, the deleted ids, and the last page."""
    adapter = fake.adapter()
    items: dict[str, NormalizedExternalItem] = {}
    gone: set[str] = set()
    for _ in range(100):
        found = await one_delta(fake, cursor, cred, size=size, adapter=adapter)
        for change in found.items:
            if change.is_deleted or change.permission_revoked:
                gone.add(change.provider_item_id)
            else:
                assert change.item is not None
                items[change.provider_item_id] = change.item
        if not found.has_more:
            return items, gone, found
        assert found.next_cursor is not None
        cursor = found.next_cursor
    raise AssertionError("the delta does not end")
