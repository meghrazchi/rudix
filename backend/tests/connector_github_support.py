"""A small in-memory GitHub served through ``httpx.MockTransport``; no network."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote
from uuid import uuid4

import httpx

from app.domains.connectors.providers.github.adapter import GitHubAdapter

ORG = str(uuid4())
CONNECTION = str(uuid4())
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
START = "2026-06-01T00:00:00Z"
Handler = Callable[[httpx.Request], httpx.Response]


def user(login: str, number: int = 1, kind: str = "User") -> dict[str, Any]:
    return {"login": login, "id": number, "type": kind}


def reader(login: str, number: int, *, pull: bool = True, kind: str = "User") -> dict[str, Any]:
    return {**user(login, number, kind), "permissions": {"pull": pull}}


def comment(number: int, body: str | None, **extra: Any) -> dict[str, Any]:
    base = {"id": number, "body": body, "user": user("bob", 2), "created_at": START}
    return {**base, **extra}


class FakeRepo:
    def __init__(self, name: str, number: int, *, private: bool = True) -> None:
        self.name = name
        self.id = number
        self.private = private
        self.branch = "main"
        self.commits: dict[str, dict[str, str]] = {}
        self.head: str | None = None
        self.issues: dict[int, dict[str, Any]] = {}
        self.lists: dict[str, list[dict[str, Any]]] = {}
        self.people: list[dict[str, Any]] | None = [reader("ann", 1), reader("bob", 2)]

    def commit(self, files: dict[str, str]) -> None:
        self.head = hashlib.sha1(json.dumps([files, len(self.commits)]).encode()).hexdigest()
        self.commits[self.head] = dict(files)

    def issue(self, number: int, *, updated: str = START, pull: bool = False, **extra: Any) -> None:
        self.issues[number] = {
            "number": number,
            "title": f"Issue {number}",
            "body": "Body",
            "state": "open",
            "user": user("ann"),
            "labels": [{"name": "bug"}],
            "comments": 0,
            "created_at": START,
            "updated_at": updated,
            **({"pull_request": {"merged_at": None}} if pull else {}),
            **extra,
        }

    def json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "full_name": self.name,
            "private": self.private,
            "visibility": "private" if self.private else "public",
            "default_branch": self.branch,
        }


class FakeGitHub:
    def __init__(self, *repos: FakeRepo) -> None:
        self.repos = {repo.name.lower(): repo for repo in repos}
        self.overrides: dict[str, Handler] = {}
        self.requests: list[httpx.Request] = []
        self.now = NOW

    def adapter(self) -> GitHubAdapter:
        return GitHubAdapter(transport=httpx.MockTransport(self.handle), now=lambda: self.now)

    def answer(self, path: str, status: int, body: Any = None, **headers: str) -> None:
        shown = {name.replace("_", "-"): value for name, value in headers.items()}
        self.overrides[path] = lambda _: httpx.Response(status, json=body, headers=shown)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.url.host == "api.github.com"
        assert request.headers["authorization"] == "Bearer test-token"
        path = request.url.raw_path.decode().split("?")[0]
        if path in self.overrides:
            return self.overrides[path](request)
        parts = [unquote(part) for part in path.strip("/").split("/")]
        repo = self.repos.get("/".join(parts[1:3]).lower())
        if parts[0] != "repos" or repo is None:
            return httpx.Response(404, json={"message": "Not Found"})
        return self._repo(repo, parts[3:], request)

    def _repo(self, repo: FakeRepo, parts: list[str], request: httpx.Request) -> httpx.Response:
        missing = httpx.Response(404, json={"message": "Not Found"})
        match parts:
            case []:
                return httpx.Response(200, json=repo.json())
            case ["collaborators"]:
                if repo.people is None:
                    return httpx.Response(403, json={"message": "Must have push access"})
                return _page(repo.people, request)
            case ["git", "ref", "heads", *branch]:
                assert "/".join(branch) == repo.branch
                if repo.head is None:
                    return httpx.Response(409, json={"message": "Git Repository is empty."})
                return httpx.Response(200, json={"object": {"sha": repo.head}})
            case ["git", "commits", sha]:
                if sha not in repo.commits:
                    return missing
                body = {"tree": {"sha": f"tree-{sha}"}, "committer": {"date": START}}
                return httpx.Response(200, json=body)
            case ["git", "trees", tree]:
                files = repo.commits[tree.removeprefix("tree-")]
                entries = [_blob(path, text) for path, text in files.items()]
                return httpx.Response(200, json={"tree": entries, "truncated": False})
            case ["contents", *path]:
                assert repo.head is not None
                text = repo.commits[repo.head].get("/".join(path))
                return missing if text is None else httpx.Response(200, content=text.encode())
            case ["issues"]:
                since = request.url.params["since"]
                found = [i for i in repo.issues.values() if i["updated_at"] >= since]
                return _page(sorted(found, key=lambda i: (i["updated_at"], i["number"])), request)
            case ["issues", number]:
                issue = repo.issues.get(int(number))
                return missing if issue is None else httpx.Response(200, json=issue)
            case ["issues" | "pulls", number, listing]:
                return _page(repo.lists.get(f"{parts[0]}/{number}/{listing}", []), request)
        return missing


def _blob(path: str, text: str) -> dict[str, Any]:
    sha = hashlib.sha1(text.encode()).hexdigest()
    return {"path": path, "mode": "100644", "type": "blob", "sha": sha, "size": len(text)}


def _page(entries: list[dict[str, Any]], request: httpx.Request) -> httpx.Response:
    size, number = int(request.url.params["per_page"]), int(request.url.params.get("page", 1))
    more = len(entries) > size * number
    # The address is hostile on purpose: only the presence of a next page may be used.
    headers = {"link": '<https://evil.example/steal>; rel="next"'} if more else {}
    return httpx.Response(200, json=entries[size * (number - 1) : size * number], headers=headers)


def credential(*repositories: str, **config: Any) -> dict[str, Any]:
    return {"access_token": "test-token", "repositories": list(repositories), **config}


async def full(
    adapter: GitHubAdapter, cred: dict[str, Any], *, page_size: int = 100, source: str | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Items by id and the cursor the engine keeps: that of the last request."""
    items: dict[str, Any] = {}
    cursor: dict[str, Any] = {}
    for _ in range(200):
        page = await adapter.list_items(
            **_context(cred, source), cursor=json.loads(json.dumps(cursor)), page_size=page_size
        )
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            assert page.next_cursor is None
            return items, cursor
        cursor = page.next_cursor or {}
    raise AssertionError("the full pass does not end")


async def delta(
    adapter: GitHubAdapter, cred: dict[str, Any], cursor: dict[str, Any], *, page_size: int = 100
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Changed items by id (None: deleted) and the next cursor."""
    changes: dict[str, Any] = {}
    for _ in range(200):
        page = await adapter.delta_sync(
            **_context(cred, None), cursor=json.loads(json.dumps(cursor)), page_size=page_size
        )
        changes.update({change.provider_item_id: change.item for change in page.items})
        assert all(change.is_deleted == (change.item is None) for change in page.items)
        cursor = page.next_cursor or {}
        if not page.has_more:
            assert not page.full_pass_needed
            return changes, cursor
    raise AssertionError("the delta does not end")


async def needs_full_pass(
    adapter: GitHubAdapter, cred: dict[str, Any], cursor: dict[str, Any]
) -> bool:
    page = await adapter.delta_sync(**_context(cred, None), cursor=cursor, page_size=100)
    assert not page.full_pass_needed or (page.items, page.has_more) == ([], False)
    return page.full_pass_needed


def _context(cred: dict[str, Any], source: str | None) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": source,
        "decrypted_credential": cred,
    }


def later(hours: int) -> str:
    return (NOW + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
