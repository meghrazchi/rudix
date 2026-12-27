"""A handwritten Zendesk help desk served through ``httpx.MockTransport``."""

from __future__ import annotations

from typing import Any

import httpx

from app.domains.connectors.providers.zendesk.adapter import ZendeskConnectorAdapter


def credential(**extra: Any) -> dict[str, Any]:
    return {
        "access_token": "placeholder-token",
        "subdomain": "acme",
        "history_months": 2,
        **extra,
    }


def article(number: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "title": f"Article {number}",
        "body": "<p>Hello <b>world</b></p>",
        "draft": False,
        "locale": "en-us",
        "section_id": 1,
        "user_segment_id": None,
        "html_url": f"https://help.example.com/a/{number}",
        "updated_at": "2026-12-01T09:00:00Z",
        **extra,
    }


def ticket(number: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "subject": f"Ticket {number}: printer",
        "status": "solved",
        "priority": "high",
        "type": "incident",
        "tags": ["b", "a"],
        "group_id": 5,
        "brand_id": 9,
        "assignee_id": 1,
        "custom_fields": [{"id": 500, "value": ["y", "x"]}, {"id": 501, "value": None}],
        "created_at": "2026-12-01T09:00:00Z",
        "updated_at": "2026-12-02T09:00:00Z",
        **extra,
    }


class FakeZendesk:
    def __init__(self) -> None:
        self.articles: list[dict[str, Any]] = []
        self.tickets: list[dict[str, Any]] = []
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.deleted: list[int] = []
        self.gone_comments: set[int] = set()
        self.forbidden: set[str] = set()
        self.users = [
            {"id": 1, "name": "Ann Agent", "role": "agent", "active": True, "suspended": False},
            {"id": 2, "name": "Pat Customer", "role": "end-user", "active": True},
        ]
        self.identities = [
            {
                "user_id": 1,
                "type": "email",
                "primary": True,
                "verification_method": "full",
                "value": "ann@example.com",
            }
        ]
        self.page_size = 100
        self.me_role = "admin"
        self.expired_cursors = 0
        self.broken_search = False
        self.queries: list[str] = []
        self.requests: list[httpx.Request] = []

    def adapter(self) -> ZendeskConnectorAdapter:
        return ZendeskConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def comment(self, number: int, text: str, **extra: Any) -> dict[str, Any]:
        return {
            "id": number,
            "author_id": 2,
            "public": True,
            "plain_body": text,
            "created_at": "2026-12-01T10:00:00Z",
            **extra,
        }

    def _paged(self, request: httpx.Request, key: str, rows: list[Any]) -> httpx.Response:
        offset = int(request.url.params.get("page[after]", 0))
        size = min(self.page_size, int(request.url.params["page[size]"]))
        more = offset + size < len(rows)
        meta = {"has_more": more, "after_cursor": str(offset + size) if more else None}
        # A link to another host: it must never be followed.
        links = {"next": "https://evil.example.net/steal"}
        return httpx.Response(
            200, json={key: rows[offset : offset + size], "meta": meta, "links": links}
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        parts = path.split("/")
        if path in self.forbidden:
            return httpx.Response(403, json={})
        if path == "/api/v2/users/me":
            return httpx.Response(200, json={"user": {"id": 1, "role": self.me_role}})
        if path == "/api/v2/help_center/articles":
            return self._paged(request, "articles", self.articles)
        if path.startswith("/api/v2/help_center/articles/"):
            found = [a for a in self.articles if a["id"] == int(parts[-1])]
            return httpx.Response(200 if found else 404, json={"article": next(iter(found), None)})
        if path == "/api/v2/search/export":
            self.queries.append(request.url.params["query"])
            if self.broken_search:
                return httpx.Response(400, json={})
            if "page[after]" in request.url.params and self.expired_cursors:
                self.expired_cursors -= 1
                return httpx.Response(400, json={})
            return self._paged(request, "results", self.tickets)
        if path == "/api/v2/deleted_tickets":
            return self._paged(request, "deleted_tickets", [{"id": i} for i in self.deleted])
        if path.endswith("/comments"):
            number = int(parts[-2])
            if number in self.gone_comments:
                return httpx.Response(404, json={})
            default = [
                self.comment(1, "It is broken"),
                self.comment(
                    2,
                    "secret note",
                    public=False,
                    author_id=1,
                    created_at="2026-12-01T11:00:00Z",
                ),
            ]
            return self._paged(request, "comments", self.comments.get(number, default))
        if path == "/api/v2/users/show_many":
            wanted = {int(i) for i in request.url.params["ids"].split(",")}
            users = [u for u in self.users if u["id"] in wanted]
            return httpx.Response(200, json={"users": users, "identities": self.identities})
        if path == "/api/v2/ticket_fields":
            return self._paged(request, "ticket_fields", [{"id": 500, "title": "Product"}])
        if path.startswith("/api/v2/tickets/"):
            found = [t for t in self.tickets if t["id"] == int(parts[-1])]
            return httpx.Response(200 if found else 404, json={"ticket": next(iter(found), None)})
        return httpx.Response(404, json={})
