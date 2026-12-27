"""A small in-memory Azure DevOps for the connector's tests, served without a network."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote
from uuid import uuid4

import httpx

from app.domains.connectors.providers.azure_devops.adapter import AzureDevOpsAdapter
from app.domains.connectors.providers.azure_devops.client import AzureDevOpsClient
from app.domains.connectors.providers.azure_devops.config import ProjectRef
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.memory import ScopedMemory

ORG_ID = str(uuid4())
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
START = "2026-06-01T00:00:00Z"
OLD = "2020-01-01T00:00:00Z"
P1 = "11111111-1111-1111-1111-111111111111"
P2 = "22222222-2222-2222-2222-222222222222"
R1 = "aaaaaaaa-0000-0000-0000-000000000001"
R2 = "aaaaaaaa-0000-0000-0000-000000000002"
W1 = "bbbbbbbb-0000-0000-0000-000000000001"
KEY = f"acme/{P1}"
Handler = Callable[[httpx.Request], httpx.Response]
_QUERY = re.compile(r".*\[System\.Id\] > (\d+) AND \[System\.ChangedDate\] >= '([^']+)'.*")


def sha(*parts: Any) -> str:
    return hashlib.sha1(repr(parts).encode(), usedforsecurity=False).hexdigest()


def person(name: str) -> dict[str, str]:
    return {"displayName": name, "uniqueName": f"{name}@example.test"}


def comment(number: int, text: str, **extra: Any) -> dict[str, Any]:
    return {"id": number, "text": text, "createdBy": person("Bob"), "createdDate": START, **extra}


class FakeAzure:
    def __init__(self) -> None:
        self.projects: dict[str, dict[str, Any]] = {P1: {"name": "One", "visibility": "private"}}
        self.repos: dict[str, list[dict[str, Any]]] = {}
        self.wikis: dict[str, list[dict[str, Any]]] = {}
        # Commits of a repository, oldest first: path to text.
        self.commits: dict[str, list[dict[str, str]]] = {}
        self.items: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.bin: list[int] = []
        self.pulls: dict[int, dict[str, Any]] = {}
        self.threads: dict[int, list[dict[str, Any]]] = {}
        self.accounts: list[Any] = ["Acme"]
        # Answers in place of the real one, by the end of the path.
        self.overrides: dict[str, Handler] = {}
        self.requests: list[httpx.Request] = []
        self.now = NOW

    # -- data --------------------------------------------------------------------------------

    def repo(self, repo_id: str = R1, name: str = "Code") -> None:
        row = {"id": repo_id, "name": name, "defaultBranch": "refs/heads/main"}
        self.repos.setdefault(P1, []).append(row)
        self.commits[repo_id] = []
        self.commit(repo_id, {"/README.md": "Hello"})

    def wiki(self, repository: str = W1, root: str = "/", branch: str = "wikiMaster") -> None:
        row = {"id": W1, "name": "Wiki", "repositoryId": repository, "mappedPath": root}
        self.wikis.setdefault(P1, []).append({**row, "versions": [{"version": branch}]})
        self.commits.setdefault(repository, [{"/Home.md": "Start"}])

    def commit(self, repo: str, files: dict[str, str]) -> None:
        self.commits[repo].append(dict(files))

    def item(self, number: int, *, project: str = P1, changed: str = START, **extra: Any) -> None:
        fields = {
            "System.Title": f"Item {number}",
            "System.Description": "<p>Body</p>",
            "System.WorkItemType": "Bug",
            "System.State": "Active",
            "System.AreaPath": "One",
            "System.TeamProject": self.projects[project]["name"],
            "System.CreatedBy": person("Ann"),
            "System.CreatedDate": START,
            "System.ChangedDate": changed,
            "System.CommentCount": len(self.comments.get(number, [])),
        }
        fields |= {name.replace("_", "."): value for name, value in extra.items()}
        self.items[number] = {"project": project, "fields": fields}

    def pull(self, number: int, **extra: Any) -> None:
        self.pulls[number] = {
            "pullRequestId": number,
            "title": f"Pull {number}",
            "description": "Please look",
            "status": "active",
            "createdBy": person("Ann"),
            "creationDate": START,
            "repository": {"id": R1, "name": "Code"},
            **extra,
        }

    # -- the adapter ---------------------------------------------------------------------------

    def adapter(self) -> AzureDevOpsAdapter:
        return AzureDevOpsAdapter(transport=httpx.MockTransport(self.handle), now=lambda: self.now)

    def answer(self, ending: str, status: int, body: Any = None, **headers: str) -> None:
        names = {name.replace("_", "-"): value for name, value in headers.items()}
        self.overrides[ending] = lambda _: httpx.Response(status, json=body, headers=names)

    def paths(self) -> list[str]:
        return [unquote(request.url.path) for request in self.requests]

    # -- the service ---------------------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        for ending, handler in self.overrides.items():
            if path.endswith(ending):
                return handler(request)
        if request.url.host == "app.vssps.visualstudio.com":
            if path.endswith("/me"):
                return httpx.Response(200, json={"id": P2})
            return self._rows([{"accountName": name} for name in self.accounts])
        parts = path.strip("/").split("/")
        if parts[1:3] == ["_apis", "projects"]:
            return self._projects(request, parts[3:])
        project, area, rest = parts[1], parts[3], parts[4:]
        if area == "wit":
            return self._work(request, project, rest)
        if area == "wiki":
            rows = self.wikis.get(project, [])
            if len(rest) == 2:
                return httpx.Response(200, json=next(r for r in rows if r["id"] == rest[1]))
            return self._rows(rows)
        return self._git(request, project, rest[1:])

    @staticmethod
    def _rows(rows: list[Any]) -> httpx.Response:
        return httpx.Response(200, json={"count": len(rows), "value": rows})

    @staticmethod
    def missing(kind: str = "") -> httpx.Response:
        return httpx.Response(404, json={"typeKey": kind})

    def _projects(self, request: httpx.Request, rest: list[str]) -> httpx.Response:
        if rest:
            found = self.projects.get(rest[0])
            return httpx.Response(200, json={"id": rest[0], **found}) if found else self.missing()
        skip, top = int(request.url.params["$skip"]), int(request.url.params["$top"])
        rows = [{"id": key, **row} for key, row in self.projects.items()]
        return self._rows(rows[skip : skip + top])

    def _work(self, request: httpx.Request, project: str, rest: list[str]) -> httpx.Response:
        if rest == ["wiql"]:
            match = _QUERY.fullmatch(json.loads(request.content)["query"])
            assert match is not None
            since = datetime.fromisoformat(match[2])
            ids = [
                number
                for number, row in sorted(self.items.items())
                if row["project"] == project
                and number > int(match[1])
                and datetime.fromisoformat(row["fields"]["System.ChangedDate"]) >= since
            ]
            top = int(request.url.params["$top"])
            return httpx.Response(200, json={"workItems": [{"id": n} for n in ids[:top]]})
        if rest == ["workitemsbatch"]:
            asked = json.loads(request.content)["ids"]
            return self._rows(
                [
                    {"id": n, "fields": self.items[n]["fields"]} if n in self.items else None
                    for n in asked
                ]
            )
        if rest == ["recyclebin"]:
            return httpx.Response(200, json=[{"id": str(n)} for n in self.bin])
        return httpx.Response(200, json={"comments": self.comments.get(int(rest[1]), [])})

    def _git(self, request: httpx.Request, project: str, rest: list[str]) -> httpx.Response:
        rows = self.repos.get(project, [])
        if not rest:
            return self._rows(rows)
        repo, params = rest[0], request.url.params
        if len(rest) == 1:
            return httpx.Response(200, json=next(row for row in rows if row["id"] == repo))
        if rest[1] == "commits":
            number = len(self.commits[repo])
            who = {"date": START}
            return self._rows([{"commitId": sha(repo, number), "committer": who}])
        if rest[1] == "items":
            return self._items(params, repo)
        if len(rest) == 2:
            return self._pulls(params)
        number = int(rest[2])
        if len(rest) == 4:
            return self._rows(self.threads.get(number, []))
        return httpx.Response(200, json={**self.pulls[number], "description": "Full text"})

    def _items(self, params: httpx.QueryParams, repo: str) -> httpx.Response:
        if path := params.get("path"):
            text = self.commits[repo][-1].get(path)
            if text is None:
                return self.missing("GitItemNotFoundException")
            head = {"content-type": "application/octet-stream"}
            return httpx.Response(200, content=text.encode(), headers=head)
        known = {sha(repo, n): files for n, files in enumerate(self.commits[repo], start=1)}
        files = known.get(params["versionDescriptor.version"])
        if files is None:
            return self.missing("GitUnresolvableToCommitException")
        rows = [
            {"path": path, "objectId": sha(text), "gitObjectType": "blob"}
            for path, text in files.items()
        ]
        return self._rows([{"path": "/", "objectId": sha(), "gitObjectType": "tree"}, *rows])

    def _pulls(self, params: httpx.QueryParams) -> httpx.Response:
        rows = [self.pulls[number] for number in sorted(self.pulls, reverse=True)]
        if params["searchCriteria.status"] == "active":
            rows = [row for row in rows if row["status"] == "active"]
        if params["searchCriteria.queryTimeRangeType"] == "closed":
            since = params["searchCriteria.minTime"]
            rows = [row for row in rows if row.get("closedDate", "") >= since]
        skip, top = int(params["$skip"]), int(params["$top"])
        return self._rows(rows[skip : skip + top])


# -- runs ----------------------------------------------------------------------------------------


def credential(scope: str = "connection-1", **config: Any) -> dict[str, Any]:
    return {
        "access_token": "placeholder",
        "connection_scope": scope,
        "projects": [KEY],
        **config,
    }


def arguments(config: dict[str, Any], cursor: dict[str, Any], page_size: int) -> dict[str, Any]:
    return {
        "organization_id": ORG_ID,
        "connection_id": str(uuid4()),
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": config,
        # The engine stores a cursor as JSON.
        "cursor": json.loads(json.dumps(cursor)),
        "page_size": page_size,
    }


async def full_pass(
    adapter: AzureDevOpsAdapter, config: dict[str, Any] | None = None, *, page_size: int = 10
) -> tuple[dict[str, NormalizedExternalItem], dict[str, Any]]:
    """All items and the cursor the engine keeps: that of the last request."""
    items: dict[str, NormalizedExternalItem] = {}
    cursor: dict[str, Any] = {}
    for _ in range(200):
        page = await adapter.list_items(**arguments(config or credential(), cursor, page_size))
        items |= {item.provider_item_id: item for item in page.items}
        if not page.has_more:
            return items, cursor
        cursor = page.next_cursor or {}
    raise AssertionError("the full pass does not end")


async def delta(
    adapter: AzureDevOpsAdapter,
    cursor: dict[str, Any],
    config: dict[str, Any] | None = None,
    *,
    page_size: int = 10,
) -> tuple[dict[str, NormalizedExternalItem | None] | None, dict[str, Any]]:
    """Changes by id, None for a removed item; None instead of all when a full pass is needed."""
    changes: dict[str, NormalizedExternalItem | None] = {}
    for _ in range(200):
        page = await adapter.delta_sync(**arguments(config or credential(), cursor, page_size))
        if page.full_pass_needed:
            return None, cursor
        for entry in page.items:
            assert entry.is_deleted is (entry.item is None)
            changes[entry.provider_item_id] = entry.item
        cursor = page.next_cursor or {}
        if not page.has_more:
            return changes, cursor
    raise AssertionError("the delta does not end")


def later(minutes: int) -> str:
    return (NOW + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


REF = ProjectRef("acme", P1)


def connect(fake: FakeAzure) -> AzureDevOpsClient:
    return AzureDevOpsClient(
        credential(), pauses=ScopedMemory(), transport=httpx.MockTransport(fake.handle)
    )


async def load(fake: FakeAzure, item_id: str, adapter: Any = None) -> str:
    found = await (adapter or fake.adapter()).download_file_content(
        provider_item_id=item_id, mime_type="text/plain", decrypted_credential=credential()
    )
    assert found is not None and found[2] == "text/plain"
    return bytes(found[0]).decode()
