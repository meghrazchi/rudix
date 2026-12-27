"""A fake Slack and run helpers for the Slack connector tests. Holds no tests itself."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx

from app.domains.connectors.providers.slack.adapter import SlackConnectorAdapter

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
ORG, CONNECTION = str(uuid4()), str(uuid4())
TOKEN = "placeholder-token"

Answer = dict[str, Any] | httpx.Response | Exception


def at(days_ago: float, micros: int = 0) -> str:
    moment = NOW - timedelta(days=days_ago)
    return f"{int(moment.timestamp())}.{micros:06d}"


def user(user_id: str, name: str, **changes: Any) -> dict[str, Any]:
    return {
        "id": user_id,
        "team_id": "T1",
        "deleted": False,
        "is_bot": False,
        "is_restricted": False,
        "is_ultra_restricted": False,
        "is_email_confirmed": True,
        "profile": {"real_name": name, "email": f"{name.lower()}@example.test"},
        **changes,
    }


def message(ts: str, text: str, user_id: str = "U1", **extra: Any) -> dict[str, Any]:
    return {"type": "message", "ts": ts, "user": user_id, "text": text, **extra}


def reply(parent: str, ts: str, text: str, user_id: str = "U2", **extra: Any) -> dict[str, Any]:
    return message(ts, text, user_id, thread_ts=parent, **extra)


def shared_file(file_id: str = "F01", **changes: Any) -> dict[str, Any]:
    return {
        "id": file_id,
        "name": "plan.pdf",
        "mode": "hosted",
        "mimetype": "application/pdf",
        "size": 9,
        "channels": ["C01"],
        "url_private_download": f"https://files.slack.com/files-pri/T1-{file_id}/download/plan.pdf",
        **changes,
    }


@dataclass
class FakeSlack:
    """The parts of Slack that the connector uses, with Slack's paging and time rules."""

    channels: dict[str, dict[str, Any]] = field(default_factory=dict)
    posts: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    users: list[dict[str, Any]] = field(
        default_factory=lambda: [user("U1", "Ann"), user("U2", "Bob")]
    )
    members: dict[str, list[str]] = field(default_factory=dict)
    files: dict[str, dict[str, Any]] = field(default_factory=dict)
    file_bytes: bytes = b"%PDF-1.4\n"
    page_cap: int = 200
    team_id: str | None = "T1"
    # Answers to give instead, by method, first one first. None: answer normally.
    script: dict[str, list[Answer | None]] = field(default_factory=dict)
    calls: list[tuple[str, dict[str, str]]] = field(default_factory=list)
    requests: list[httpx.Request] = field(default_factory=list)

    def channel(self, channel_id: str = "C01", name: str = "general", **changes: Any) -> None:
        self.channels[channel_id] = {
            "id": channel_id,
            "name": name,
            "is_private": False,
            "is_member": True,
            **changes,
        }
        self.posts.setdefault(channel_id, [])

    def count(self, method: str) -> int:
        return sum(1 for name, _ in self.calls if name == method)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "files.slack.com":
            method, params = "download", {}
        else:
            assert request.url.host == "slack.com"
            method = request.url.path.removeprefix("/api/")
            params = dict(request.url.params)
        self.calls.append((method, params))
        waiting = self.script.get(method)
        answer = waiting.pop(0) if waiting else None
        if answer is None:
            handler: Callable[[dict[str, str]], Any] = getattr(self, "_" + method.replace(".", "_"))
            answer = handler(params)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    def _page(self, rows: list[Any], params: dict[str, str], name: str) -> dict[str, Any]:
        start = int(params.get("cursor") or 0)
        end = start + min(int(params["limit"]), self.page_cap)
        after = str(end) if end < len(rows) else ""
        return {"ok": True, name: rows[start:end], "response_metadata": {"next_cursor": after}}

    def _auth_test(self, params: dict[str, str]) -> dict[str, Any]:
        return {"ok": True, "team_id": self.team_id, "url": "https://acme.slack.com/"}

    def _users_list(self, params: dict[str, str]) -> dict[str, Any]:
        return self._page(self.users, params, "members")

    def _conversations_info(self, params: dict[str, str]) -> dict[str, Any]:
        found = self.channels.get(params["channel"])
        if found is None:
            return {"ok": False, "error": "channel_not_found"}
        return {"ok": True, "channel": found}

    def _conversations_list(self, params: dict[str, str]) -> dict[str, Any]:
        return self._page(list(self.channels.values()), params, "channels")

    def _conversations_members(self, params: dict[str, str]) -> dict[str, Any]:
        return self._page(self.members.get(params["channel"], []), params, "members")

    def _top(self, channel_id: str) -> list[dict[str, Any]]:
        posts = self.posts[channel_id]
        found = []
        for post in posts:
            if post.get("thread_ts") not in (None, post["ts"]):
                if post.get("subtype") == "thread_broadcast":
                    found.append(post)
                continue
            replies = sum(1 for p in posts if p.get("thread_ts") == post["ts"] and p is not post)
            found.append(
                {**post, "thread_ts": post["ts"], "reply_count": replies} if replies else post
            )
        return found

    def _conversations_history(self, params: dict[str, str]) -> dict[str, Any]:
        inside = [
            post
            for post in self._top(params["channel"])
            if params["oldest"] < post["ts"] < params["latest"]
        ]
        inside.sort(key=lambda post: post["ts"], reverse=True)
        limit = min(int(params["limit"]), self.page_cap)
        return {"ok": True, "messages": inside[:limit], "has_more": len(inside) > limit}

    def _conversations_replies(self, params: dict[str, str]) -> dict[str, Any]:
        ts = params["ts"]
        thread = sorted(
            (p for p in self.posts[params["channel"]] if ts in (p["ts"], p.get("thread_ts"))),
            key=lambda post: post["ts"],
        )
        if not thread:
            return {"ok": False, "error": "thread_not_found"}
        page = self._page(thread, params, "messages")
        if params.get("cursor"):  # Slack may repeat the parent.
            page["messages"] = [thread[0], *page["messages"]]
        return {**page, "has_more": bool(page["response_metadata"]["next_cursor"])}

    def _files_info(self, params: dict[str, str]) -> dict[str, Any]:
        return {"ok": True, "file": self.files[params["file"]]}

    def _download(self, params: dict[str, str]) -> httpx.Response:
        return httpx.Response(
            200, content=self.file_bytes, headers={"content-type": "application/pdf"}
        )


def credential(**changes: Any) -> dict[str, Any]:
    return {
        "access_token": TOKEN,
        "team_id": "T1",
        "channel_ids": ["C01"],
        "connection_scope": f"{ORG}:{CONNECTION}",
        **changes,
    }


def make_adapter(slack: FakeSlack, *, now: datetime = NOW) -> SlackConnectorAdapter:
    return SlackConnectorAdapter(
        transport=slack.transport(), now=lambda: now, sleep=AsyncMock(return_value=None)
    )


def arguments(cursor: dict[str, Any], cred: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": cred or credential(),
        "cursor": json.loads(json.dumps(cursor)),  # The engine stores cursors as JSON.
        "page_size": 100,
    }


async def full(
    adapter: SlackConnectorAdapter, cred: dict[str, Any] | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The items of a full pass and the cursor the engine keeps: the last requested one."""
    items: dict[str, Any] = {}
    cursor: dict[str, Any] = {}
    for _ in range(200):
        page = await adapter.list_items(**arguments(cursor, cred))
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            return items, cursor
        assert page.next_cursor is not None
        cursor = page.next_cursor
    raise AssertionError("the full pass does not end")


async def delta(
    adapter: SlackConnectorAdapter, cursor: dict[str, Any], cred: dict[str, Any] | None = None
) -> tuple[dict[str, Any], set[str], dict[str, Any]]:
    """Changed items, deleted ids, and the next cursor."""
    items: dict[str, Any] = {}
    deleted: set[str] = set()
    for _ in range(200):
        page = await adapter.delta_sync(**arguments(cursor, cred))
        for change in page.items:
            if change.is_deleted:
                deleted.add(change.provider_item_id)
            else:
                items[change.provider_item_id] = change.item
        assert page.next_cursor is not None
        cursor = page.next_cursor
        if not page.has_more:
            return items, deleted, cursor
    raise AssertionError("the change run does not end")


async def text_of(
    adapter: SlackConnectorAdapter, item_id: str, cred: dict[str, Any] | None = None
) -> str:
    loaded = await adapter.download_file_content(
        provider_item_id=item_id, mime_type="text/plain", decrypted_credential=cred or credential()
    )
    assert loaded is not None
    assert loaded[1:] == ("slack.txt", "text/plain")
    return loaded[0].decode()


def workspace() -> FakeSlack:
    """One channel: a thread, two loose messages on one day, one on another, and noise."""
    slack = FakeSlack()
    slack.channel()
    parent = at(2)
    slack.posts["C01"] = [
        message(at(400), "too old"),
        message(at(40), "An older note"),
        message(parent, "How do we <https://x.test|deploy>, <@U2>?"),
        reply(parent, at(1.9), "Run the script &amp; wait"),
        reply(parent, at(1.8), "I am a bot", bot_id="B1"),
        message(at(1.7), "joined", subtype="channel_join"),
        message(at(1.6), "First loose"),
        message(at(1.55), "Second loose", "U2"),
        message(at(1.65), "Beep", subtype="bot_message", bot_id="B1"),
    ]
    return slack


THREAD, DAY = f"thread:C01:{at(2)}", "day:C01:2026-06-13"
