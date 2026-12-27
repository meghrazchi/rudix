"""Smartsheet: large sheets in pages, rows that change in between, and sheets that are closed."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.smartsheet import adapter as adapter_module
from app.domains.connectors.providers.smartsheet.adapter import SmartsheetConnectorAdapter
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)


class Big:
    """Sheets with one-column rows; ``adapter`` is replaced to act as a new process."""

    def __init__(self, **sheets: list[int]) -> None:
        self.sheets = {name.lstrip("s"): list(rows) for name, rows in sheets.items()}
        self.closed: dict[str, int] = {}
        self.reads = 0
        self.credential: dict[str, Any] = {
            "access_token": "placeholder",
            "connection_scope": "one",
            "sources": [f"sheet:{number}" for number in self.sheets],
            "include_attachments": False,
            "include_discussions": False,
        }
        self.ids = {
            "organization_id": str(uuid4()),
            "connection_id": str(uuid4()),
            "external_source_id": None,
            "provider_source_id": None,
        }
        self.restart()

    def restart(self) -> None:
        self.adapter = SmartsheetConnectorAdapter(transport=httpx.MockTransport(self._answer))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/shares"):
            return httpx.Response(200, json={"items": []})
        number = request.url.path.split("/")[3]
        if number in self.closed:
            return httpx.Response(self.closed[number], json={"errorCode": 1004})
        if request.url.path.endswith("/children"):
            return httpx.Response(200, json={"data": []})
        rows = self.sheets[number]
        page = int(request.url.params["page"])
        self.reads += page == 1
        answer = {
            "name": "Big",
            "totalRowCount": len(rows),
            "columns": [{"id": 1, "title": "A", "primary": True}],
            "rows": [
                {"id": row, "cells": [{"columnId": 1, "value": f"v{row}"}]}
                for row in rows[(page - 1) * 1000 : page * 1000]
            ],
        }
        return httpx.Response(200, json=answer)

    async def page(self, cursor: dict, *, delta: bool = False, size: int = 100) -> Any:
        read = self.adapter.delta_sync if delta else self.adapter.list_items
        return await read(
            **self.ids,
            decrypted_credential=self.credential,
            cursor=json.loads(json.dumps(cursor)),
            page_size=size,
        )

    async def run(self, cursor: dict | None = None, *, size: int = 100) -> tuple[list[Any], dict]:
        """A full pass, or a delta from ``cursor``; and the cursor the engine keeps."""
        found: list[Any] = []
        delta, now = cursor is not None, cursor or {}
        for _ in range(200):
            page = await self.page(now, delta=delta, size=size)
            assert len(page.items) <= size or not page.has_more
            found += page.items
            if not page.has_more:
                assert not getattr(page, "full_pass_needed", False)
                return found, page.next_cursor or now
            now = page.next_cursor
        raise AssertionError("no end")

    async def text(self, item_id: str) -> str:
        content = await self.adapter.download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=self.credential
        )
        assert content is not None
        return content[0].decode()


def rows_in(text: str) -> set[int]:
    return {int(line.removeprefix("Row: v")) for line in text.splitlines() if "Row: v" in line}


async def test_every_text_of_a_very_large_sheet_costs_no_read_of_its_own() -> None:
    account = Big(s7=list(range(1, 45_001)))
    items, _ = await account.run()
    ids = [item.provider_item_id for item in items]
    assert len(ids) == len(set(ids)) > 5000
    assert account.reads == 1, "the pages of one pass share one read"
    account.restart()
    account.reads = 0
    texts = [await account.text(item_id) for item_id in ids[:4] + ids[-3:]]
    assert texts[0].startswith("Big") and 1 in rows_in(texts[1]) and 45_000 in rows_in(texts[-1])
    assert account.reads == 1
    with pytest.raises(ConnectorContentError, match="no longer exists"):
        await account.text("rows:7:99999")


async def test_a_sheet_is_read_again_for_each_page_when_it_may_not_be_held(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(adapter_module, "MAX_HELD_CHARS", 10)
    account = Big(s7=list(range(1, 200)))
    items, _ = await account.run(size=10)
    assert account.reads == -(-len(items) // 10)
    account.restart()
    monkeypatch.setattr(adapter_module, "_MANY_ITEMS", 5)
    assert 1 in rows_in(await account.text(items[1].provider_item_id))


async def test_rows_that_change_between_two_pages_are_neither_lost_nor_doubled() -> None:
    account = Big(s7=list(range(100, 400)))
    first = await account.page((await account.page({}, size=5)).next_cursor, size=5)
    seen = {item.provider_item_id for item in first.items}
    # Rows before the place and after it come and go, and the process starts again.
    account.sheets["7"] = [*range(1, 60), *range(130, 380)]
    account.restart()
    page = first
    while page.has_more:
        cursor = page.next_cursor
        page = await account.page(cursor, size=5)
        new = {item.provider_item_id for item in page.items}
        assert not new & seen
        seen |= new
    known = seen
    for _ in range(2):
        changes, cursor = await account.run(cursor, size=5)
        known = known | {change.provider_item_id for change in changes if not change.is_deleted}
        known -= {change.provider_item_id for change in changes if change.is_deleted}
    fresh, _ = await account.run()
    assert known == {item.provider_item_id for item in fresh}
    listed: list[int] = []
    for item in fresh[1:]:
        listed += rows_in(await account.text(item.provider_item_id))
    assert sorted(listed) == sorted(account.sheets["7"])


async def test_a_sheet_that_closes_between_two_pages_leaves_with_the_next_run() -> None:
    account = Big(s7=list(range(1, 100)), s8=[1])
    page = await account.page((await account.page({}, size=5)).next_cursor, size=5)
    sent = {item.provider_item_id for item in page.items}
    account.closed["7"] = 404
    account.restart()
    while page.has_more:
        cursor = page.next_cursor
        page = await account.page(cursor, size=5)
    changes, cursor = await account.run(cursor)
    assert {change.provider_item_id for change in changes if change.is_deleted} == sent
    assert set(cursor["known"]) == {"8"}


@pytest.mark.parametrize("status", [403, 404])
async def test_when_everything_is_closed_nothing_is_emptied(status: int) -> None:
    account = Big(s7=[1, 2], s8=[3])
    account.credential["sources"].append("workspace:9")
    _, cursor = await account.run()
    account.closed = {"7": status, "8": status, "9": status}
    removed: list[Any] = []
    page = await account.page(cursor, delta=True)
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        while page.has_more:
            page = await account.page(page.next_cursor, delta=True)
            removed += page.items
    assert not removed
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        await account.run()
    # A workspace that opens and holds nothing is an answer; so is one sheet that opens.
    del account.closed["9"]
    changes, _ = await account.run(cursor)
    assert {change.provider_item_id for change in changes if change.is_deleted} >= {"sheet:7"}
    account.closed = {"7": status, "9": status}
    changes, _ = await account.run(cursor)
    assert {c.provider_item_id for c in changes if c.is_deleted} == {"sheet:7", "rows:7:1"}
