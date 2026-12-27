"""A small Jira Cloud in memory for the connector tests, and checks of the registration."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx

from app.domains.admin.services.audit_service import sanitize_metadata
from app.domains.connectors.providers.jira.adapter import JiraConnectorAdapter
from app.domains.connectors.providers.jira.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.jira.registration import REGISTRATION
from app.domains.connectors.services.provider_adapter import default_sync_adapter_registry
from app.domains.connectors.services.provider_registry import build_default_provider_registry
from app.domains.connectors.services.setup_schema import missing_settings

CLOUD = "11111111-2222-3333-4444-555555555555"
OTHER_CLOUD = "99999999-2222-3333-4444-555555555555"
ORG, CONNECTION = str(uuid4()), str(uuid4())
SITE = {"id": CLOUD, "url": "https://acme.atlassian.net", "scopes": ["read:jira-work"]}
OTHER_SITE = {**SITE, "id": OTHER_CLOUD, "url": "https://other.atlassian.net"}
CREDENTIAL: dict[str, Any] = {
    "access_token": "placeholder",
    "connection_scope": "org-a:1",
    "accessible_resources": [SITE],
    "project_keys": ["ABC"],
}


def doc(*texts: str) -> dict[str, Any]:
    paragraphs = [{"type": "paragraph", "content": [{"type": "text", "text": t}]} for t in texts]
    return {"type": "doc", "version": 1, "content": paragraphs}


def person(account: str, **extra: Any) -> dict[str, Any]:
    return {
        "accountId": account,
        "accountType": "atlassian",
        "displayName": f"Name {account}",
        "active": True,
        **extra,
    }


def comment(number: int, text: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": str(number),
        "author": person("ann"),
        "body": doc(text),
        "created": f"2026-05-01T10:{number % 60:02d}:00.000+0000",
        "jsdPublic": True,
        **extra,
    }


def issue(number: int, *, project: int = 10, key: str = "ABC", **fields: Any) -> dict[str, Any]:
    comments = fields.pop("comments", [])
    return {
        "id": str(1000 + number),
        "key": f"{key}-{number}",
        "fields": {
            "summary": f"Issue {number}",
            "issuetype": {"name": "Bug"},
            "status": {"name": "In review", "statusCategory": {"key": "indeterminate"}},
            "project": {"id": str(project), "key": key, "name": "Alphabet"},
            "description": doc(f"Text {number}"),
            "reporter": person("rita"),
            "assignee": person("adam"),
            "created": "2026-05-01T09:00:00.000+0000",
            "updated": "2026-05-02T09:00:00.000+0000",
            "security": None,
            "issuerestriction": {"issuerestrictions": {}},
            "comment": {"comments": comments[:20], "total": len(comments)},
            "attachment": [],
            **fields,
        },
    }


def holder(kind: str, value: str | None = None) -> dict[str, Any]:
    return {"type": kind} if value is None else {"type": kind, "parameter": "x", "value": value}


class FakeJira:
    """Answers like Jira for the calls the connector makes. ``answers`` overrides a path."""

    def __init__(self) -> None:
        self.projects: dict[str, dict[str, Any]] = {
            "ABC": {"id": "10", "key": "ABC", "simplified": False, "lead": person("lea")}
        }
        self.browse: list[dict[str, Any]] = [holder("group", "g1")]
        self.levels: dict[str, list[dict[str, Any]]] = {}
        self.groups: dict[str, list[dict[str, Any]]] = {"g1": [person("ann"), person("bob")]}
        self.roles: dict[str, list[dict[str, Any]]] = {}
        self.issues: list[dict[str, Any]] = []
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self.files: dict[str, bytes] = {}
        self.time_zone: str | None = "UTC"
        self.search_page = 2
        self.answers: dict[str, Callable[[httpx.Request], httpx.Response]] = {}
        self.requests: list[httpx.Request] = []
        self.adapter = JiraConnectorAdapter(transport=httpx.MockTransport(self.handle))

    @property
    def queries(self) -> list[str]:
        """The JQL of every search so far."""
        return [
            json.loads(request.content)["jql"]
            for request in self.requests
            if request.method == "POST"
        ]

    def fail(self, path: str, status: int, *, body: str = "", **headers: str) -> None:
        self.answers[path] = lambda _: httpx.Response(status, text=body, headers=headers)

    def reply(self, path: str, data: Any) -> None:
        self.answers[path] = lambda _: httpx.Response(200, json=data)

    def calls(self, path: str) -> int:
        return sum(request.url.path.endswith(path) for request in self.requests)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.url.host == "api.atlassian.com"
        assert request.headers["Authorization"] == "Bearer placeholder"
        path = re.sub(f"^/ex/jira/({CLOUD}|{OTHER_CLOUD})/rest/api/3/", "", request.url.path)
        if path in self.answers:
            return self.answers[path](request)
        found = self._answer(path, request)
        if found is None:
            return httpx.Response(404, json={})
        if isinstance(found, bytes):
            return httpx.Response(200, content=found)
        return httpx.Response(200, json=found)

    def _answer(self, path: str, request: httpx.Request) -> Any:
        params = request.url.params
        if path == "myself":
            return {"timeZone": self.time_zone}
        if path == "search/jql":
            return self._search(json.loads(request.content))
        if path == "group/member":
            members = self.groups.get(params["groupId"])
            return None if members is None else self._list(members, params, "values")
        if match := re.fullmatch(r"project/(\w+)(/\w+)?(/\w+)?", path):
            return self._project(*match.groups())
        if re.fullmatch(r"issuesecurityschemes/7/members", path):
            rows = [
                {"issueSecurityLevelId": level, "holder": entry}
                for level, holders in self.levels.items()
                for entry in holders
            ]
            return self._list(rows, params, "values") if rows else None
        if match := re.fullmatch(r"issue/(\d+)(/comment)?", path):
            found = next((entry for entry in self.issues if entry["id"] == match[1]), None)
            if found is None or not match[2]:
                return found
            stored = self.comments[match[1]]
            page = self._list(stored, params, "comments")
            return {name: page[name] for name in ("comments", "total")}
        if match := re.fullmatch(r"attachment/content/(\d+)", path):
            assert params["redirect"] == "false"
            return self.files.get(match[1])
        return None

    def _project(self, name: str, part: str | None, role: str | None) -> Any:
        project = next((p for p in self.projects.values() if name in (p["id"], p["key"])), None)
        if project is None or part is None:
            return project
        if part == "/permissionscheme":
            grants = [{"permission": "BROWSE_PROJECTS", "holder": h} for h in self.browse]
            return {
                "permissions": [
                    {"permission": "EDIT_ISSUES", "holder": {"type": "anyone"}},
                    *grants,
                ]
            }
        if part == "/issuesecuritylevelscheme" and self.levels:
            return {"id": 7, "levels": [{"id": level} for level in self.levels]}
        if part == "/role" and role and role[1:] in self.roles:
            return {"actors": self.roles[role[1:]]}
        return None

    def _list(self, rows: list[dict[str, Any]], params: httpx.QueryParams, key: str) -> Any:
        start = int(params["startAt"])
        page = rows[start : start + int(params["maxResults"])]
        return {
            key: page,
            "total": len(rows),
            "isLast": start + len(page) >= len(rows),
            "nextPage": "https://evil.example.com/steal",
        }

    def _search(self, body: dict[str, Any]) -> dict[str, Any]:
        assert "updated" in body["fields"]
        start = int(body.get("nextPageToken", "t0")[1:])
        end = start + min(self.search_page, body["maxResults"])
        answer = {"issues": self.issues[start:end], "isLast": end >= len(self.issues)}
        return answer if answer["isLast"] else {**answer, "nextPageToken": f"t{end}"}


def call(cursor: dict[str, Any], credential: dict[str, Any] | None = None) -> dict[str, Any]:
    """The arguments of a sync call."""
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": credential or CREDENTIAL,
        "cursor": json.loads(json.dumps(cursor)),  # cursors are stored as JSON
        "page_size": 100,
    }


async def full_pass(
    jira: FakeJira, credential: dict[str, Any] | None = None
) -> tuple[list[Any], dict[str, Any]]:
    """Items of a full pass, and the cursor the engine keeps: that of the last request."""
    cursor: dict[str, Any] = {}
    items: list[Any] = []
    while True:
        page = await jira.adapter.list_items(**call(cursor, credential))
        items += page.items
        if not page.has_more:
            return items, cursor
        assert page.next_cursor is not None
        cursor = page.next_cursor


async def delta(
    jira: FakeJira, cursor: dict[str, Any], credential: dict[str, Any] | None = None
) -> tuple[list[Any], dict[str, Any]]:
    items: list[Any] = []
    while True:
        page = await jira.adapter.delta_sync(**call(cursor, credential))
        items += [entry.item for entry in page.items]
        assert page.next_cursor is not None
        cursor = page.next_cursor
        if not page.has_more:
            return items, cursor


def test_package_is_found_and_registered() -> None:
    assert default_sync_adapter_registry.get("jira") is ADAPTER
    assert build_default_provider_registry().get(PROVIDER_KEY) is not None


def test_scopes_only_read() -> None:
    assert REGISTRATION.oauth is not None
    scopes = REGISTRATION.oauth.allowed_scopes - {"offline_access"}
    assert all(scope.startswith("read:") for scope in scopes)


def test_settings_survive_the_credential_store() -> None:
    names = REGISTRATION.config_schema["properties"]
    assert missing_settings(REGISTRATION, {}) == ["project_keys"]
    stored = {name: "ABC" for name in names} | {"accessible_resources": [SITE]}
    assert sanitize_metadata(stored) == stored
