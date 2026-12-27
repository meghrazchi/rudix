"""An in-memory Dropbox for the connector tests (handwritten answers, no network)."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.dropbox.adapter import DropboxAdapter
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import DeltaItem

ORG = str(uuid4())
CONNECTION = str(uuid4())
ME = "dbid:me"


def credential(**config: Any) -> dict[str, Any]:
    return {
        "access_token": "placeholder-token",
        "connection_scope": f"{ORG}:{CONNECTION}",
        "folders": ["/Docs"],
        **config,
    }


def file(path: str, identifier: str, **extra: Any) -> dict[str, Any]:
    return {
        ".tag": "file",
        "id": identifier,
        "name": path.rsplit("/", 1)[-1],
        "path_lower": path.lower(),
        "path_display": path,
        "size": 10,
        "rev": "r1",
        "content_hash": "h1",
        "server_modified": "2026-01-02T03:04:05Z",
        **extra,
    }


def folder(path: str, identifier: str, **extra: Any) -> dict[str, Any]:
    return {
        ".tag": "folder",
        "id": identifier,
        "name": path.rsplit("/", 1)[-1],
        "path_lower": path.lower(),
        "path_display": path,
        **extra,
    }


def deleted(path: str) -> dict[str, Any]:
    return {".tag": "deleted", "name": path.rsplit("/", 1)[-1], "path_lower": path.lower()}


def in_share(scope: str) -> dict[str, Any]:
    return {"sharing_info": {"parent_shared_folder_id": scope}}


def member(account: str, level: str = "viewer") -> dict[str, Any]:
    return {"access_type": {".tag": level}, "user": {"account_id": account}}


def group(identifier: str) -> dict[str, Any]:
    return {"access_type": {".tag": "editor"}, "group": {"group_id": identifier}}


def error(summary: str, status: int = 409, **body: Any) -> httpx.Response:
    return httpx.Response(status, json={"error_summary": summary, "error": body})


class FakeDropbox:
    """``listings`` answers list_folder; ``pages`` answers continue, by cursor."""

    def __init__(self) -> None:
        self.listings: dict[str, Any] = {"/docs": []}
        self.pages: dict[str, Any] = {}
        self.folder_members: dict[str, Any] = {}
        self.file_members: dict[str, Any] = {}
        self.accounts: dict[str, dict[str, Any]] = {}
        self.shared: list[str] = []
        self.overrides: dict[str, Any] = {}
        self.root_info: dict[str, Any] = {".tag": "user", "root_namespace_id": "1"}
        self.requests: list[httpx.Request] = []
        self.files: dict[str, tuple[str, bytes]] = {}

    def routes(self) -> list[str]:
        return [request.url.path.removeprefix("/2/") for request in self.requests]

    def adapter(self) -> DropboxAdapter:
        return DropboxAdapter(httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        route = request.url.path.removeprefix("/2/")
        if route in self.overrides:
            override = self.overrides[route]
            if isinstance(override, Exception):
                raise override
            return override(request) if callable(override) else override
        if route == "files/download":
            identifier = json.loads(request.headers["Dropbox-API-Arg"])["path"]
            if identifier not in self.files:
                return error("path/not_found/")
            name, content = self.files[identifier]
            return httpx.Response(
                200, content=content, headers={"Dropbox-API-Result": json.dumps({"name": name})}
            )
        argument = json.loads(request.content)
        return getattr(self, "_" + route.replace("/", "_"))(argument)

    def _users_get_current_account(self, _: None) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "account_id": ME,
                "email": "me@example.com",
                "email_verified": True,
                "root_info": self.root_info,
            },
        )

    def _users_get_account_batch(self, argument: dict[str, Any]) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "account_id": account,
                    "email": f"{account[5:]}@example.com",
                    "email_verified": True,
                    **self.accounts.get(account, {}),
                }
                for account in argument["account_ids"]
            ],
        )

    def _listing(self, answer: Any, cursor: str) -> httpx.Response:
        if isinstance(answer, httpx.Response):
            return answer
        if isinstance(answer, dict):
            return httpx.Response(200, json=answer)
        return httpx.Response(200, json={"entries": answer, "cursor": cursor, "has_more": False})

    def _files_list_folder(self, argument: dict[str, Any]) -> httpx.Response:
        path = argument["path"]
        if path not in self.listings:
            return error("path/not_found/..")
        return self._listing(self.listings[path], f"end:{path}")

    def _files_list_folder_continue(self, argument: dict[str, Any]) -> httpx.Response:
        cursor = argument["cursor"]
        answer = self.pages.get(cursor, [])
        return self._listing(answer, cursor)

    def _sharing_list_folders(self, _: dict[str, Any]) -> httpx.Response:
        entries = [{"shared_folder_id": identifier} for identifier in self.shared]
        return httpx.Response(200, json={"entries": entries})

    def _sharing_list_folder_members(self, argument: dict[str, Any]) -> httpx.Response:
        answer = self.folder_members.get(argument["shared_folder_id"])
        if answer is None:
            return error("invalid_id/")
        return httpx.Response(200, json=answer)

    def _sharing_list_file_members(self, argument: dict[str, Any]) -> httpx.Response:
        answer = self.file_members.get(argument["file"])
        if answer is None:
            return error("access_error/invalid_file/")
        return httpx.Response(200, json=answer)


async def full_pass(
    adapter: DropboxAdapter, cred: dict[str, Any], source: str | None = None
) -> tuple[list[NormalizedExternalItem], dict[str, Any]]:
    """Pages like the engine does; returns the items and the cursor it would keep."""
    items: list[NormalizedExternalItem] = []
    cursor: dict[str, Any] = {}
    for _ in range(50):
        page = await adapter.list_items(
            organization_id=ORG,
            connection_id=CONNECTION,
            external_source_id=None,
            provider_source_id=source,
            decrypted_credential=cred,
            cursor=json.loads(json.dumps(cursor)),
            page_size=100,
        )
        items.extend(page.items)
        if not page.has_more:
            return items, cursor
        assert page.next_cursor is not None
        cursor = page.next_cursor
    raise AssertionError("full pass did not end")


async def delta_run(
    adapter: DropboxAdapter, cred: dict[str, Any], cursor: dict[str, Any]
) -> tuple[list[DeltaItem], dict[str, Any], bool]:
    """``(changes, cursor, full pass needed)``."""
    changes: list[DeltaItem] = []
    for _ in range(50):
        page = await adapter.delta_sync(
            organization_id=ORG,
            connection_id=CONNECTION,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=cred,
            cursor=json.loads(json.dumps(cursor)),
            page_size=100,
        )
        changes.extend(page.items)
        assert page.next_cursor is not None
        cursor = page.next_cursor
        if not page.has_more:
            return changes, cursor, page.full_pass_needed
        assert not page.full_pass_needed
    raise AssertionError("delta did not end")


async def delta(
    adapter: DropboxAdapter, cred: dict[str, Any], cursor: dict[str, Any]
) -> tuple[list[DeltaItem], dict[str, Any]]:
    changes, cursor, _ = await delta_run(adapter, cred, cursor)
    return changes, cursor


def upserted(changes: list[DeltaItem]) -> list[str]:
    return sorted(c.provider_item_id for c in changes if not c.is_deleted)


def removed(changes: list[DeltaItem]) -> list[str]:
    return sorted(c.provider_item_id for c in changes if c.is_deleted)
