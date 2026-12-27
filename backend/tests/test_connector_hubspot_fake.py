"""A handwritten HubSpot served by ``httpx.MockTransport``. No network."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.hubspot.adapter import HubSpotConnectorAdapter
from app.domains.connectors.services.provider_adapter import DeltaItem

ORG = str(uuid4())
CONNECTION = str(uuid4())
NOW = 1_800_000_000.0
NOW_MS = int(NOW * 1000)
CREDENTIAL = {"access_token": "placeholder", "hub_id": "123"}
IDS = {"organization_id": ORG, "connection_id": CONNECTION}
PLURAL = ("companies", "deals", "tickets", "notes", "users")


def iso(ms: int) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(ms / 1000, tz=UTC).isoformat()


class FakeHubSpot:
    def __init__(self) -> None:
        self.objects: dict[str, dict[int, dict[str, Any]]] = {name: {} for name in PLURAL}
        self.archived: dict[str, list[dict[str, Any]]] = {name: [] for name in PLURAL}
        self.links: dict[tuple[str, str], list[str]] = {}
        self.owners = {"7": ("Olga", "Owner")}
        self.settings_users: list[dict[str, Any]] = []
        self.definitions: dict[str, list[dict[str, Any]]] = {}
        self.overrides: dict[str, httpx.Response] = {}
        self.requests: list[httpx.Request] = []

    # -- data ------------------------------------------------------------------

    def put(self, kind: str, record_id: int, modified: int = NOW_MS - 10**7, **props: str) -> None:
        self.objects[kind][record_id] = {**props, "hs_lastmodifieddate": iso(modified)}

    def note(self, note_id: int, parent: tuple[str, int], body: str, **props: Any) -> None:
        self.put("notes", note_id, hs_note_body=body, hs_timestamp=iso(NOW_MS - 10**6), **props)
        self.links.setdefault((parent[0], str(parent[1])), []).append(str(note_id))

    def archive(self, kind: str, record_id: int, at: int, **extra: Any) -> None:
        self.objects[kind].pop(record_id, None)
        self.archived[kind].append({"id": str(record_id), "archivedAt": iso(at), **extra})

    def adapter(self, **options: Any) -> HubSpotConnectorAdapter:
        return HubSpotConnectorAdapter(
            transport=httpx.MockTransport(self.handle), clock=lambda: NOW, **options
        )

    # -- server ----------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        for fragment, response in self.overrides.items():
            if fragment in path:
                return response
        body = json.loads(request.content) if request.content else {}
        parts = path.strip("/").split("/")
        query = request.url.params
        if parts[:2] == ["crm", "objects"]:
            kind = parts[3]
            if parts[-1] == "search":
                return self._search(kind, body)
            if parts[-1] == "read":
                return self._batch(kind, body)
            if query.get("archived") == "true":
                return self._page(self.archived[kind], query)
            rows = [
                {"id": str(i), "properties": props}
                for i, props in sorted(self.objects[kind].items())
            ]
            return self._page(rows, query)
        if parts[:2] == ["crm", "properties"]:
            return httpx.Response(200, json={"results": self.definitions.get(parts[3], [])})
        if parts[:2] == ["crm", "associations"]:
            return self._associations(parts[3], parts[4], body)
        if parts[:2] == ["crm", "owners"]:
            rows = [
                {"id": key, "firstName": first, "lastName": last}
                for key, (first, last) in self.owners.items()
            ]
            if len(parts) == 4:
                row = next((r for r in rows if r["id"] == parts[3]), None)
                if row is None or query.get("archived") == "true":
                    return httpx.Response(404, json={})
                return httpx.Response(200, json=row)
            return self._page([] if query.get("archived") == "true" else rows, query)
        if parts[:2] == ["settings", "users"]:
            return self._page(self.settings_users, query)
        return httpx.Response(404, json={})

    def _page(self, rows: list[dict[str, Any]], query: httpx.QueryParams) -> httpx.Response:
        start = int(query.get("after", "0"))
        end = start + int(query.get("limit", "100"))
        payload: dict[str, Any] = {"results": rows[start:end]}
        if end < len(rows):
            payload["paging"] = {"next": {"after": str(end)}}
        return httpx.Response(200, json=payload)

    def _search(self, kind: str, body: dict[str, Any]) -> httpx.Response:
        rules = {f["propertyName"]: f["value"] for f in body["filterGroups"][0]["filters"]}
        floor = iso(int(rules.get("hs_lastmodifieddate", "0")))
        ids = [
            i
            for i, props in sorted(self.objects[kind].items())
            if i > int(rules["hs_object_id"]) and props["hs_lastmodifieddate"] >= floor
        ]
        payload: dict[str, Any] = {
            "total": len(ids),
            "results": [{"id": str(i)} for i in ids[: body["limit"]]],
        }
        if len(ids) > body["limit"]:
            payload["paging"] = {"next": {"after": str(body["limit"])}}
        return httpx.Response(200, json=payload)

    def _batch(self, kind: str, body: dict[str, Any]) -> httpx.Response:
        rows, errors = [], []
        for entry in body["inputs"]:
            props = self.objects[kind].get(int(entry["id"]))
            if props is None:
                errors.append({"category": "OBJECT_NOT_FOUND"})
                continue
            wanted = {k: v for k, v in props.items() if k in body["properties"]}
            rows.append({"id": entry["id"], "properties": wanted})
        status = 207 if errors else 200
        return httpx.Response(status, json={"results": rows, "errors": errors})

    def _associations(self, source: str, target: str, body: dict[str, Any]) -> httpx.Response:
        rows, errors = [], []
        for entry in body["inputs"]:
            key = entry["id"]
            if source == "notes":
                found = [
                    parent
                    for (kind, parent), notes in self.links.items()
                    if kind == target and key in notes
                ]
            else:
                found = self.links.get((source, key), [])
            if not found:
                errors.append(
                    {
                        "category": "VALIDATION_ERROR",
                        "subCategory": "crm.associations.NO_ASSOCIATIONS_FOUND",
                    }
                )
                continue
            start = int(entry.get("after", "0"))
            row: dict[str, Any] = {
                "from": {"id": key},
                "to": [{"toObjectId": int(v)} for v in found[start : start + 2]],
            }
            if start + 2 < len(found):
                row["paging"] = {"next": {"after": str(start + 2)}}
            rows.append(row)
        return httpx.Response(207 if errors else 200, json={"results": rows, "errors": errors})


async def full_pass(
    adapter: HubSpotConnectorAdapter, credential: dict[str, Any], page_size: int = 100
) -> tuple[dict[str, Any], dict]:
    items: dict[str, Any] = {}
    cursor: dict = {}
    while True:
        page = await adapter.list_items(
            **IDS,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=credential,
            cursor=cursor,
            page_size=page_size,
        )
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            return items, cursor
        cursor = json.loads(json.dumps(page.next_cursor))


async def delta_pass(
    adapter: HubSpotConnectorAdapter,
    credential: dict[str, Any],
    cursor: dict,
    page_size: int = 100,
) -> tuple[list[DeltaItem], dict]:
    changes: list[DeltaItem] = []
    while True:
        page = await adapter.delta_sync(
            **IDS,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=credential,
            cursor=cursor,
            page_size=page_size,
        )
        changes += page.items
        cursor = json.loads(json.dumps(page.next_cursor))
        if not page.has_more:
            return changes, cursor
