"""A small in-memory GitLab served through ``httpx.MockTransport``; no network, no tests here."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote, urlencode
from uuid import uuid4

import httpx

from app.domains.connectors.providers.gitlab.adapter import GitLabAdapter

ORG = str(uuid4())
CONNECTION = str(uuid4())
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
START = "2026-06-01T00:00:00.000Z"
API = "/api/v4/projects/7"
Handler = Callable[[httpx.Request], httpx.Response]


def member(number: int, level: int = 30, **extra: Any) -> dict[str, Any]:
    base = {"id": number, "username": f"u{number}", "state": "active", "access_level": level}
    return {**base, **extra}


def note(number: int, body: str | None, **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "body": body,
        "author": {"username": "bob"},
        "created_at": START,
        "system": False,
        "internal": False,
        "confidential": False,
        **extra,
    }


def sha(*parts: Any) -> str:
    return hashlib.sha1(repr(parts).encode()).hexdigest()


class FakeProject:
    def __init__(self, number: int = 7, path: str = "acme/docs") -> None:
        self.id = number
        self.path = path
        self.fields: dict[str, Any] = {
            "visibility": "private",
            "default_branch": "main",
            "empty_repo": True,
            "created_at": START,
            "repository_access_level": "enabled",
            "issues_access_level": "enabled",
            "merge_requests_access_level": "enabled",
            "wiki_access_level": "enabled",
        }
        self.commits: dict[str, dict[str, str]] = {}
        self.head = ""
        self.threads: dict[tuple[str, int], dict[str, Any]] = {}
        self.notes: dict[str, list[dict[str, Any]]] = {}
        self.wiki: dict[str, dict[str, Any]] = {}
        self.people: list[dict[str, Any]] | None = [member(1), member(2, 10)]

    def commit(self, files: dict[str, str]) -> None:
        self.head = sha(sorted(files.items()), len(self.commits))
        self.commits[self.head] = dict(files)
        self.fields["empty_repo"] = False

    def thread(self, number: int, *, listing: str = "issues", **extra: Any) -> None:
        self.threads[listing, number] = {
            "iid": number,
            "title": f"Title {number}",
            "description": "Body",
            "state": "opened",
            "author": {"username": "ann"},
            "labels": ["bug"],
            "user_notes_count": 0,
            "created_at": START,
            "updated_at": START,
            **({"confidential": False} if listing == "issues" else {}),
            **extra,
        }

    def merge_request(self, number: int, **extra: Any) -> None:
        self.thread(number, listing="merge_requests", **extra)

    def page(self, slug: str, content: str, **extra: Any) -> None:
        self.wiki[slug] = {"slug": slug, "title": slug, "content": content, **extra}


class FakeGitLab:
    def __init__(self, *projects: FakeProject) -> None:
        self.projects = {str(project.id): project for project in projects}
        self.overrides: dict[str, Handler] = {}
        self.requests: list[httpx.Request] = []
        self.now = NOW

    def adapter(self) -> GitLabAdapter:
        return GitLabAdapter(transport=httpx.MockTransport(self.handle), now=lambda: self.now)

    def answer(self, path: str, status: int, body: Any = None, **headers: str) -> None:
        shown = {name.replace("_", "-"): value for name, value in headers.items()}
        self.overrides[path] = lambda _: httpx.Response(status, json=body, headers=shown)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.method == "GET" and request.url.host == "gitlab.com"
        assert request.headers["authorization"] == "Bearer test-token"
        path = request.url.raw_path.decode().split("?")[0]
        if path in self.overrides:
            return self.overrides[path](request)
        parts = [unquote(part) for part in path.removeprefix("/api/v4/projects/").split("/")]
        project = self.projects.get(parts[0])
        return MISSING if project is None else self._project(project, parts[1:], request)

    def _project(
        self, project: FakeProject, parts: list[str], request: httpx.Request
    ) -> httpx.Response:
        query = request.url.params
        match parts:
            case []:
                base = {"id": project.id, "path_with_namespace": project.path}
                return httpx.Response(200, json={**base, **project.fields})
            case ["members", "all"]:
                if project.people is None:
                    return httpx.Response(403, json={"message": "403 Forbidden"})
                return numbered(project.people, request)
            case ["repository", "branches", _]:
                commit = {"id": project.head, "committed_date": START}
                return httpx.Response(200, json={"commit": commit})
            case ["repository", "tree"]:
                if (files := project.commits.get(query["ref"])) is None:
                    return MISSING
                rows = tree(files, query.get("path", ""), recursive="recursive" in query)
                return keyset(rows, request, "page_token")
            case ["repository", "files", path, "raw"]:
                text = project.commits[project.head].get(path)
                return MISSING if text is None else httpx.Response(200, content=text.encode())
            case ["issues" | "merge_requests" as listing]:
                found = [
                    thread
                    for (kind, _), thread in project.threads.items()
                    if kind == listing and thread["updated_at"] >= query["updated_after"]
                ]
                found.sort(key=lambda t: (t["updated_at"], t["iid"]))
                if listing == "issues":
                    return keyset(found, request, "cursor")
                return numbered(found, request)
            case ["issues" | "merge_requests" as listing, number]:
                thread = project.threads.get((listing, int(number)))
                return MISSING if thread is None else httpx.Response(200, json=thread)
            case ["issues" | "merge_requests" as listing, number, "notes"]:
                return numbered(project.notes.get(f"{listing}/{number}", []), request)
            case ["wikis"]:
                return httpx.Response(200, json=list(project.wiki.values()))
            case ["wikis", slug]:
                return httpx.Response(200, json=project.wiki[slug])
        return MISSING


MISSING = httpx.Response(404, json={"message": "404 Not Found"})


def entry(path: str, **extra: Any) -> dict[str, Any]:
    return {"path": path, "mode": "100644", "type": "blob", "id": "b", **extra}


def tree(files: dict[str, str], folder: str, *, recursive: bool) -> list[dict[str, Any]]:
    start = f"{folder}/" if folder else ""
    rows: dict[str, dict[str, Any]] = {}
    for path in sorted(p for p in files if p.startswith(start)):
        parts = path.removeprefix(start).split("/")
        for depth in range(1, len(parts) if recursive else min(len(parts), 2)):
            name = start + "/".join(parts[:depth])
            inside = sorted(f for f in files.items() if f[0].startswith(f"{name}/"))
            rows[name] = entry(name, type="tree", mode="040000", id=sha(inside))
        if recursive or len(parts) == 1:
            rows[path] = entry(path, id=sha(files[path]))
    return list(rows.values())


def next_link(request: httpx.Request, **position: Any) -> dict[str, str]:
    query = urlencode({**request.url.params, **position})
    return {
        "link": f'<https://gitlab.com/x>; rel="first", <https://gitlab.com/y?{query}>; rel="next"'
    }


def numbered(rows: list[dict[str, Any]], request: httpx.Request) -> httpx.Response:
    size, page = int(request.url.params["per_page"]), int(request.url.params.get("page", 1))
    headers = next_link(request, page=page + 1) if len(rows) > size * page else {}
    return httpx.Response(200, json=rows[size * (page - 1) : size * page], headers=headers)


def keyset(rows: list[dict[str, Any]], request: httpx.Request, name: str) -> httpx.Response:
    assert request.url.params["pagination"] == "keyset"
    start = int(request.url.params.get(name, "at-0").removeprefix("at-"))
    end = start + int(request.url.params["per_page"])
    headers = next_link(request, **{name: f"at-{end}"}) if end < len(rows) else {}
    return httpx.Response(200, json=rows[start:end], headers=headers)


def credential(*projects: str, **config: Any) -> dict[str, Any]:
    chosen = list(projects or ("7",))
    return {
        "access_token": "test-token",
        "connection_scope": "org:1",
        "projects": chosen,
        **config,
    }


def context(cred: dict[str, Any], source: str | None = None) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": source,
        "decrypted_credential": cred,
    }


async def full(
    gitlab: FakeGitLab, cred: dict[str, Any], *, page_size: int = 100, source: str | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Items by id and the cursor the engine keeps: that of the last request."""
    items: dict[str, Any] = {}
    cursor: dict[str, Any] = {}
    for _ in range(200):
        page = await gitlab.adapter().list_items(
            **context(cred, source), cursor=json.loads(json.dumps(cursor)), page_size=page_size
        )
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            return items, cursor
        cursor = page.next_cursor or {}
    raise AssertionError("the full pass does not end")


async def delta(
    gitlab: FakeGitLab, cred: dict[str, Any], cursor: dict[str, Any], *, page_size: int = 100
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Changed items by id (None: deleted) and the next cursor; wiki pages always come."""
    changes: dict[str, Any] = {}
    for _ in range(200):
        page = await gitlab.adapter().delta_sync(
            **context(cred), cursor=json.loads(json.dumps(cursor)), page_size=page_size
        )
        changes.update({change.provider_item_id: change.item for change in page.items})
        assert not page.full_pass_needed
        cursor = page.next_cursor or {}
        if not page.has_more:
            return changes, cursor
    raise AssertionError("the delta does not end")


async def needs_full_pass(gitlab: FakeGitLab, cred: dict[str, Any], cursor: dict[str, Any]) -> bool:
    page = await gitlab.adapter().delta_sync(**context(cred), cursor=cursor, page_size=100)
    return page.full_pass_needed and not page.items and not page.has_more


def later(hours: int) -> str:
    return (NOW + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
