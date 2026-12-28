"""A handwritten Intercom workspace served through ``httpx.MockTransport``."""

from __future__ import annotations

import json
import time
from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.intercom.adapter import IntercomConnectorAdapter

ORG = str(uuid4())
CONNECTION = str(uuid4())


def now() -> int:
    """The current second. Read in the test: the adapter compares it with the real clock."""
    return int(time.time())


def credential(**extra: Any) -> dict[str, Any]:
    return {
        "access_token": "placeholder-token",
        "workspace_address": "app.intercom.com",
        **extra,
    }


def article(number: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": str(number),
        "title": f"Article {number}",
        "description": "In short",
        "body": "<p>Hello <b>world</b></p>",
        "state": "published",
        "help_center_audience": "everyone",
        "url": f"https://help.example.com/en/articles/{number}",
        "updated_at": now() - 5000,
        **extra,
    }


def internal(number: int, **extra: Any) -> dict[str, Any]:
    base = {"id": number, "title": f"Rule {number}", "body": "<p>Be kind</p>", "locale": "en"}
    return {**base, "updated_at": now() - 5000, **extra}


def talk(number: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": str(number),
        "title": f"Talk {number}",
        "state": "closed",
        "created_at": now() - 6000,
        "updated_at": now() - 5000,
        "admin_assignee_id": 7,
        "source": {"body": "<p>Help</p>", "author": {"type": "lead", "name": "Carl"}},
        "conversation_parts": {"conversation_parts": []},
        **extra,
    }


def error(status: int, code: str = "", **headers: str) -> httpx.Response:
    return httpx.Response(status, json={"errors": [{"code": code}]}, headers=headers)


class FakeIntercom:
    def __init__(self) -> None:
        self.articles: list[dict[str, Any]] = []
        self.internal: list[dict[str, Any]] = []
        self.published: set[int] | None = None
        self.talks: list[dict[str, Any]] = []
        self.deleted: list[dict[str, Any]] = []
        self.me: dict[str, Any] = {
            "id": "1",
            "email": "vera@example.com",
            "email_verified": True,
            "app": {"id_code": "ws1", "region": "US"},
        }
        self.admins: list[dict[str, Any]] = [
            {"id": "1", "email": "vera@example.com"},
            {"id": "2", "email": "olga@example.com"},
        ]
        self.live = True
        # Path -> answers given once, in order, before the real one.
        self.answers: dict[str, list[httpx.Response]] = {}
        # Not in the list although they exist.
        self.skipped: set[str] = set()
        self.calls: list[httpx.Request] = []

    def adapter(self) -> IntercomConnectorAdapter:
        return IntercomConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def paths(self) -> list[str]:
        return [call.url.path for call in self.calls]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        if self.answers.get(path):
            return self.answers[path].pop(0)
        single = {
            "/me": self.me,
            "/admins": {"admins": self.admins},
            "/help_center/help_centers": {
                "data": [{"website_turned_on": self.live, "url": "https://help.example.com"}]
            },
        }
        if path in single:
            return httpx.Response(200, json=single[path])
        if path == "/conversations/search":
            return self._search(json.loads(request.content))
        lists = {
            "/articles": ("data", [a for a in self.articles if a["id"] not in self.skipped]),
            "/internal_articles": ("data", self.internal),
            "/content/search": ("data", self._published()),
            "/conversations/deleted": ("conversations", self.deleted),
        }
        if path in lists:
            return self._page(request, *lists[path])
        _, kind, number = path.split("/")
        rows = {"articles": self.articles, "internal_articles": self.internal}.get(kind, self.talks)
        found = [row for row in rows if str(row["id"]) == number]
        return httpx.Response(200, json=found[0]) if found else error(404, "not_found")

    def _published(self) -> list[dict[str, Any]]:
        ids = {row["id"] for row in self.internal} if self.published is None else self.published
        return [{"type": "internal_article", "id": str(number)} for number in sorted(ids)]

    @staticmethod
    def _page(request: httpx.Request, key: str, rows: list[Any]) -> httpx.Response:
        page, size = (int(request.url.params[name]) for name in ("page", "per_page"))
        pages = {"page": str(page), "total_pages": -(-len(rows) // size)}
        return httpx.Response(
            200, json={key: rows[(page - 1) * size : page * size], "pages": pages}
        )

    def _search(self, asked: dict[str, Any]) -> httpx.Response:
        rows = sorted(self.talks, key=lambda row: row["updated_at"])
        for test in asked["query"]["value"]:
            if test["field"] == "state":
                rows = [row for row in rows if row["state"] == test["value"]]
            else:
                rows = [row for row in rows if row["updated_at"] > test["value"]]
        size = asked["pagination"]["per_page"]
        start = int(asked["pagination"].get("starting_after", "0"))
        end = start + size
        following = {"starting_after": str(end)} if end < len(rows) else None
        listed = {"conversations": rows[start:end], "pages": {"next": following}}
        return httpx.Response(200, json=listed)


def call(**extra: Any) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "page_size": 100,
        **extra,
    }


async def full(
    fake: FakeIntercom, cred: dict[str, Any], **extra: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The items of a full pass and the cursor of its last page request."""
    cursor: dict[str, Any] = {}
    items: dict[str, Any] = {}
    for _ in range(50):
        page = await fake.adapter().list_items(
            **call(decrypted_credential=cred, cursor=cursor, **extra)
        )
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            return items, cursor
        assert page.next_cursor is not None
        cursor = json.loads(json.dumps(page.next_cursor))
    raise AssertionError("endless full pass")


async def delta(
    fake: FakeIntercom, cred: dict[str, Any], cursor: dict[str, Any], **extra: Any
) -> tuple[dict[str, Any], set[str], dict[str, Any] | None]:
    """Changed items, removed ids, and the next cursor; None when a full pass is needed."""
    changed: dict[str, Any] = {}
    gone: set[str] = set()
    for _ in range(50):
        page = await fake.adapter().delta_sync(
            **call(decrypted_credential=cred, cursor=cursor, **extra)
        )
        changed.update({e.provider_item_id: e.item for e in page.items if not e.is_deleted})
        gone.update(e.provider_item_id for e in page.items if e.is_deleted)
        if page.full_pass_needed:
            return changed, gone, None
        assert page.next_cursor is not None
        cursor = json.loads(json.dumps(page.next_cursor))
        if not page.has_more:
            return changed, gone, cursor
    raise AssertionError("endless delta")
