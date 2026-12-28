"""A small in-memory Bitbucket served through ``httpx.MockTransport``; no network, no tests here."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote, urlencode
from uuid import uuid4

import httpx

from app.domains.connectors.providers.bitbucket.adapter import BitbucketAdapter

ORG = str(uuid4())
CONNECTION = str(uuid4())
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
START = "2026-06-01T00:00:00.000000+00:00"
HOST = "https://api.bitbucket.org"
WORKSPACE = "11111111-1111-4111-8111-111111111111"
Handler = Callable[[httpx.Request], httpx.Response]


def uuid(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012}"


def key(number: int = 7, workspace: str = WORKSPACE) -> str:
    return f"{workspace}/{uuid(number)}"


KEY = key()
REPO = f"/2.0/repositories/{{{WORKSPACE}}}/{{{uuid(7)}}}"
READERS = f"/2.0/workspaces/{{{WORKSPACE}}}/permissions/repositories/{{{uuid(7)}}}"


def person(number: int, permission: str = "read", **extra: Any) -> dict[str, Any]:
    user = {"type": "user", "uuid": f"{{{uuid(number)}}}", "display_name": f"P{number}", **extra}
    return {"type": "repository_permission", "permission": permission, "user": user}


def comment(text: str | None, **extra: Any) -> dict[str, Any]:
    return {
        "content": {"raw": text},
        "user": {"type": "user", "display_name": "Bob"},
        "created_on": START,
        "deleted": False,
        "pending": False,
        **extra,
    }


def entry(path: str, **extra: Any) -> dict[str, Any]:
    return {"type": "commit_file", "path": path, "size": 5, "attributes": [], **extra}


def directory(path: str) -> dict[str, Any]:
    return {"type": "commit_directory", "path": path}


class FakeRepo:
    def __init__(self, number: int = 7, full_name: str = "acme/docs") -> None:
        self.id = uuid(number)
        self.fields: dict[str, Any] = {
            "uuid": f"{{{self.id}}}",
            "full_name": full_name,
            "is_private": True,
            "mainbranch": {"name": "main"},
        }
        self.commits: dict[str, dict[str, str]] = {}
        self.head = ""
        self.pulls: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.people: list[dict[str, Any]] | None = [person(1), person(2, "admin")]

    def commit(self, files: dict[str, str]) -> None:
        material = repr((sorted(files.items()), len(self.commits)))
        self.head = hashlib.sha1(material.encode()).hexdigest()
        self.commits[self.head] = dict(files)

    def pull(self, number: int, **extra: Any) -> None:
        self.pulls[number] = {
            "id": number,
            "title": f"Title {number}",
            "summary": {"raw": "Body"},
            "state": "OPEN",
            "author": {"type": "user", "display_name": "Ann"},
            "comment_count": 0,
            "created_on": START,
            "updated_on": START,
            **extra,
        }


class FakeBitbucket:
    def __init__(self, *repos: FakeRepo) -> None:
        self.repos = {repo.id: repo for repo in repos}
        self.overrides: dict[str, Handler] = {}
        self.requests: list[httpx.Request] = []
        self.now = NOW
        # Levels of folders in one list above which Bitbucket gives up.
        self.most_levels = 100

    def adapter(self) -> BitbucketAdapter:
        """A new process: nothing is remembered."""
        return BitbucketAdapter(transport=httpx.MockTransport(self.handle), now=lambda: self.now)

    def answer(self, path: str, status: int, body: Any = None, **headers: str) -> None:
        shown = {name.replace("_", "-"): value for name, value in headers.items()}
        self.overrides[path] = lambda _: httpx.Response(status, json=body, headers=shown)

    def asked(self, part: str) -> list[httpx.Request]:
        return [request for request in self.requests if part in request.url.path]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.method == "GET" and request.url.host == "api.bitbucket.org"
        assert request.headers["authorization"] == "Bearer test-token"
        path = unquote(request.url.raw_path.decode().split("?")[0])
        if path in self.overrides:
            return self.overrides[path](request)
        found = re.fullmatch(
            r"/2\.0/(repositories|workspaces)/\{([^/]+)\}/"
            r"(?:permissions/repositories/)?\{([^/]+)\}(?:/(.*))?",
            path,
        )
        repo = self.repos.get(found[3]) if found and found[2] == WORKSPACE else None
        if found is None or repo is None:
            return MISSING
        if found[1] == "workspaces":
            if repo.people is None:
                return httpx.Response(403, json={"type": "error"})
            return listed(repo.people, request)
        return self._repository(repo, found[4] or "", request)

    def _repository(self, repo: FakeRepo, rest: str, request: httpx.Request) -> httpx.Response:
        query = request.url.params
        if not rest:
            return httpx.Response(200, json=repo.fields)
        kind, _, detail = rest.partition("/")
        if kind == "refs":
            target = {"hash": repo.head, "date": START}
            other = {"name": "main-old", "target": {}}
            rows = [other, {"name": "main", "target": target}] if repo.head else [other]
            return listed(rows, request)
        if kind == "commit":
            known = detail in repo.commits
            return httpx.Response(200, json={"hash": detail}) if known else MISSING
        if kind == "diffstat":
            assert query.get("topic") == "false"
            new, old = (repo.commits.get(sha) for sha in detail.split(".."))
            if new is None or old is None:
                return MISSING
            return listed(differences(old, new), request)
        if kind == "src":
            return self._source(repo, detail, request)
        assert kind == "pullrequests"
        if not detail:
            since = query["q"].rpartition(" ")[2]
            rows = [pull for pull in repo.pulls.values() if pull["updated_on"] >= since]
            return listed(sorted(rows, key=lambda p: (p["updated_on"], p["id"])), request)
        number, _, more = detail.partition("/")
        if more:
            return listed(repo.comments.get(int(number), []), request)
        return httpx.Response(200, json=repo.pulls[int(number)])

    def _source(self, repo: FakeRepo, detail: str, request: httpx.Request) -> httpx.Response:
        sha, _, path = detail.partition("/")
        files = repo.commits.get(sha)
        if files is None:
            return MISSING
        meta = request.url.params.get("format") == "meta"
        if path in files:
            content = files[path].encode()
            if meta:
                return httpx.Response(200, json=entry(path, size=len(content)))
            return httpx.Response(200, content=content)
        start = f"{path}/" if path else ""
        inside = [name for name in files if name.startswith(start)]
        if not inside:
            return MISSING
        if meta:
            return httpx.Response(200, json=directory(path))
        depth = int(request.url.params["max_depth"])
        if depth > self.most_levels:
            return httpx.Response(555)
        rows: dict[str, dict[str, Any]] = {}
        for name in sorted(inside):
            parts = name.removeprefix(start).split("/")
            for level in range(1, min(len(parts) - 1, depth) + 1):
                folder = start + "/".join(parts[:level])
                rows[folder] = directory(folder)
            if len(parts) <= depth:
                rows[name] = entry(name, size=len(files[name].encode()))
        return listed(sorted(rows.values(), key=lambda e: e["path"].count("/")), request)


MISSING = httpx.Response(404, json={"type": "error"})


def differences(old: dict[str, str], new: dict[str, str]) -> list[dict[str, Any]]:
    return [
        {
            "old": {"path": path} if path in old else None,
            "new": {"path": path} if path in new else None,
        }
        for path in sorted(old.keys() | new.keys())
        if old.get(path) != new.get(path)
    ]


def listed(rows: list[Any], request: httpx.Request) -> httpx.Response:
    start, size = int(request.url.params.get("page", 0)), int(request.url.params["pagelen"])
    assert 10 <= size <= 500
    body: dict[str, Any] = {"values": rows[start : start + size]}
    if start + size < len(rows):
        query = urlencode({**request.url.params, "page": start + size})
        body["next"] = f"{HOST}{request.url.raw_path.decode().split('?')[0]}?{query}"
    return httpx.Response(200, json=body)


def credential(*repositories: str, **config: Any) -> dict[str, Any]:
    return {
        "access_token": "test-token",
        "connection_scope": "org:1",
        "repositories": list(repositories or (KEY,)),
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
    service: FakeBitbucket, cred: dict[str, Any], *, page_size: int = 100, source: str | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Items by id and the cursor the engine keeps: that of the last request."""
    items: dict[str, Any] = {}
    cursor: dict[str, Any] = {}
    for _ in range(300):
        page = await service.adapter().list_items(
            **context(cred, source), cursor=json.loads(json.dumps(cursor)), page_size=page_size
        )
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            return items, cursor
        assert page.next_cursor != cursor
        cursor = page.next_cursor or {}
    raise AssertionError("the full pass does not end")


async def delta(
    service: FakeBitbucket, cred: dict[str, Any], cursor: dict[str, Any], *, page_size: int = 100
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Changed items by id (None: deleted) and the next cursor."""
    changes: dict[str, Any] = {}
    for _ in range(300):
        page = await service.adapter().delta_sync(
            **context(cred), cursor=json.loads(json.dumps(cursor)), page_size=page_size
        )
        changes.update({change.provider_item_id: change.item for change in page.items})
        assert not page.full_pass_needed
        cursor = page.next_cursor or {}
        if not page.has_more:
            return changes, cursor
    raise AssertionError("the delta does not end")


async def needs_full_pass(
    service: FakeBitbucket, cred: dict[str, Any], cursor: dict[str, Any]
) -> bool:
    page = await service.adapter().delta_sync(**context(cred), cursor=cursor, page_size=100)
    return page.full_pass_needed and not page.items and not page.has_more


def later(hours: int) -> str:
    return (NOW + timedelta(hours=hours)).isoformat(timespec="microseconds")
