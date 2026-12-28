"""A handwritten Basecamp account behind ``httpx.MockTransport``. No tests of its own."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.basecamp.adapter import BasecampAdapter

ACCOUNT = "900"
PROJECT = "77"
API = f"https://3.basecampapi.com/{ACCOUNT}"
ORG, CONNECTION = str(uuid4()), str(uuid4())


def credential(**settings: Any) -> dict[str, Any]:
    return {
        "access_token": "placeholder-token",
        "connection_scope": "one",
        "projects": [f"{ACCOUNT}/{PROJECT}"],
        **settings,
    }


def project(**changes: Any) -> dict[str, Any]:
    dock = [{"name": name, "enabled": True} for name in ("message_board", "todoset", "vault")]
    return {"id": 77, "status": "active", "name": "Laptop", "dock": dock, **changes}


def row(kind: str, number: int, **changes: Any) -> dict[str, Any]:
    parent = {"Message": "Message::Board", "Todo": "Todolist"}.get(kind, "Vault")
    found: dict[str, Any] = {
        "id": number,
        "type": kind,
        "status": "active",
        "title": f"{kind} {number}",
        "visible_to_clients": False,
        "updated_at": "2026-05-01T10:00:00.000Z",
        "comments_count": 0,
        "bucket": {"id": 77},
        "parent": {"type": parent, "title": "Launch"},
        "content": "<div>Hello<br>world &amp; all</div>",
    }
    if kind == "Todo":
        found.update(description="<p>Do it</p>", content="Do it now")
    if kind == "Upload":
        found.update(
            filename="a.txt",
            byte_size=5,
            download_url=f"{API}/buckets/77/uploads/{number}/download/a.txt",
        )
    return {**found, **changes}


def comment(number: int, **changes: Any) -> dict[str, Any]:
    return {
        "id": number,
        "status": "active",
        "visible_to_clients": False,
        "created_at": "2026-05-02T10:00:00.000Z",
        "content": "<div>Agreed</div>",
        "creator": {"name": "Ann"},
        **changes,
    }


def person(number: int, **changes: Any) -> dict[str, Any]:
    return {"id": number, "personable_type": "User", "client": False, **changes}


class Fake:
    """Routes by path. ``answers`` override a path with a response or a list of rows."""

    def __init__(self) -> None:
        self.projects = [project()]
        self.items: dict[str, list[dict[str, Any]]] = {
            "Message": [row("Message", 1)],
            "Document": [],
            "Todo": [],
            "Upload": [],
        }
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.people = [person(1), person(2, client=True), person(3, personable_type="Agent")]
        self.answers: dict[str, Any] = {}
        self.requests: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self.handle)
        self.adapter = BasecampAdapter(transport=self.transport)

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix(f"/{ACCOUNT}")
        if request.url.path.endswith("projects/recordings.json"):
            path = f"/list/{request.url.params['type']}"
        elif "/download/" not in path:
            path = path.removeprefix(f"/buckets/{PROJECT}")
        if path in self.answers:
            answer = self.answers[path]
            if isinstance(answer, httpx.Response):
                return answer
            if isinstance(answer, Exception):
                raise answer
            return httpx.Response(200, json=answer)
        if path == "/projects.json":
            return httpx.Response(200, json=self.projects)
        if path.startswith("/list/"):
            return httpx.Response(200, json=self.items[path.removeprefix("/list/")])
        if path.endswith("/comments.json"):
            return httpx.Response(200, json=self.comments.get(int(path.split("/")[2]), []))
        if path.endswith("/people.json"):
            return httpx.Response(200, json=self.people)
        number = path.rsplit("/", 1)[-1].removesuffix(".json")
        for rows in self.items.values():
            for found in rows:
                if str(found.get("id")) == number:
                    return httpx.Response(200, json=found)
        return httpx.Response(404, json={})

    async def listed(self, **settings: Any) -> list[Any]:
        """Every item of a full pass."""
        items: list[Any] = []
        cursor: dict = {}
        while True:
            page = await self.adapter.list_items(
                organization_id=ORG,
                connection_id=CONNECTION,
                external_source_id=None,
                provider_source_id=None,
                decrypted_credential=credential(**settings),
                cursor=cursor,
                page_size=50,
            )
            items += page.items
            if not page.has_more:
                return items
            assert page.next_cursor is not None
            cursor = page.next_cursor
