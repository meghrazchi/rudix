"""A fake Guru workspace for the connector tests."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.guru.adapter import GuruConnectorAdapter
from app.domains.connectors.schemas.access import ItemAccess

ORG = str(uuid4())
CONNECTION = str(uuid4())
Answer = httpx.Response


def credential(**settings: Any) -> dict[str, Any]:
    return {
        "service_account_json": {"email": "a@example.test", "user_token": "placeholder-token"},
        "collections": ["c1"],
        **settings,
    }


def user(name: str, **more: Any) -> dict[str, Any]:
    return {"email": f"{name}@Example.test", "status": "ACTIVE", **more}


def card(card_id: str, **more: Any) -> dict[str, Any]:
    return {
        "id": card_id,
        "preferredPhrase": f"Title {card_id}",
        "content": f"<p>Body {card_id}</p>",
        "slug": f"T{card_id}/title",
        "collection": {"id": "c1", "name": "Help"},
        "shareStatus": "TEAM",
        "verificationState": "TRUSTED",
        "boards": [],
        **more,
    }


class Fake:
    """Answers by path; ``fail`` replaces the answer of one path."""

    def __init__(self, *cards: dict[str, Any]) -> None:
        self.cards = {row["id"]: row for row in cards}
        self.listed: list[str] | None = None
        self.page = 50
        self.fail: dict[str, Callable[[], Answer]] = {}
        self.collections = [{"id": "c1", "name": "Help"}, {"id": "c2", "name": "Sales"}]
        self.access = [{"groupId": "g1", "role": "MEMBER"}]
        self.members = {"g1": [user("ann"), user("bob")], "g2": [user("cat")]}
        self.parents: dict[str, dict[str, Any]] = {}
        self.folder_permissions: dict[str, list[str]] = {}
        self.calls: list[str] = []

    def adapter(self) -> GuruConnectorAdapter:
        return GuruConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> Answer:
        assert request.method == "GET" and request.url.host == "api.getguru.com"
        path = request.url.path.removeprefix("/api/v1")
        self.calls.append(path)
        if path in self.fail:
            return self.fail[path]()
        match path.strip("/").split("/"):
            case ["collections"]:
                return Answer(200, json=self.collections)
            case ["collections", _, "groups"]:
                return Answer(200, json=self.access)
            case ["search", "cardmgr"]:
                return self.search(request)
            case ["cards", card_id, "extended"]:
                found = self.cards.get(card_id)
                return Answer(200, json=found) if found else Answer(404)
            case ["cards", _, "folders"]:
                return Answer(200, json=[{"id": "f1", "title": "Guides"}])
            case ["folders", folder, "parent"]:
                found = self.parents.get(folder)
                return Answer(200, json=found) if found else Answer(404)
            case ["folders", folder, "effectivepermissions"]:
                rows = [
                    {"role": "MEMBER", "group": {"id": group}}
                    for group in self.folder_permissions.get(folder, [])
                ]
                return Answer(200, json={"boardPermissions": [{"permissions": rows}]})
            case ["groups", group, "members"]:
                if group not in self.members:
                    return Answer(404)
                return Answer(200, json=[{"user": row} for row in self.members[group]])
        return Answer(404)

    def search(self, request: httpx.Request) -> Answer:
        ids = list(self.cards) if self.listed is None else self.listed
        start = int(request.url.params.get("token", "0"))
        headers = {}
        if start + self.page < len(ids):
            link = f"https://api.getguru.com/api/v1/search/cardmgr?token={start + self.page}"
            headers["link"] = f'< {link}>; rel="next-page"'
        rows = [self.cards[i] for i in ids[start : start + self.page]]
        return Answer(200, json=rows, headers=headers)


async def run(
    adapter: GuruConnectorAdapter, method: str, cursor: dict, cred: dict | None = None
) -> Any:
    return await getattr(adapter, method)(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=str(uuid4()),
        provider_source_id=None,
        decrypted_credential=cred or credential(),
        cursor=cursor,
        page_size=50,
    )


async def full(fake: Fake, cred: dict | None = None) -> tuple[dict[str, Any], dict]:
    adapter, cursor, items = fake.adapter(), {}, {}
    for _ in range(20):
        page = await run(adapter, "list_items", cursor, cred)
        items |= {item.provider_item_id: item for item in page.items}
        if not page.has_more:
            return items, cursor
        cursor = page.next_cursor
    raise AssertionError("the pass does not end")


async def delta(fake: Fake, cursor: dict, cred: dict | None = None) -> tuple[list, dict, bool]:
    adapter, changes = fake.adapter(), []
    for _ in range(20):
        page = await run(adapter, "delta_sync", cursor, cred)
        changes += page.items
        cursor = page.next_cursor or {}
        if not page.has_more:
            return changes, cursor, page.full_pass_needed
    raise AssertionError("the delta does not end")


def readers(access: ItemAccess) -> set[str]:
    return {reader.provider_id for reader in access.readers}
