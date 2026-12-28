"""ClickUp: tasks that disappear while a list is read, and tasks that are refused in part."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.clickup import client
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)
from tests.test_connector_clickup_support import Fake, ok

SPACE = "111"


def refuse(status: int, **body: Any) -> httpx.Response:
    return httpx.Response(status, json=body)


class Moving(Fake):
    """Many tasks in lists of ``size``; ``after`` names what is deleted once a task was read."""

    def __init__(self, count: int, size: int = 100) -> None:
        super().__init__()
        self.credential.update(include_docs=False, include_attachments=False)
        self.rows = [self._row(f"t{number:03}") for number in range(count)]
        self.size = size
        self.after: dict[str, list[str]] = {}
        self.replies["/9001/task"] = self._listing
        self.replies["/comment"] = self._comments
        self.replies["/effective"] = refuse(404)

    @staticmethod
    def _row(task_id: str) -> dict[str, Any]:
        return {"id": task_id, "name": task_id, "space": {"id": SPACE}, "date_updated": "1"}

    def _listing(self, request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        shown = self.rows[page * self.size : (page + 1) * self.size]
        return ok({"tasks": shown, "last_page": (page + 1) * self.size >= len(self.rows)})

    def _comments(self, request: httpx.Request) -> httpx.Response:
        for gone in self.after.pop(request.url.path.split("/")[-2], []):
            self.rows = [row for row in self.rows if row["id"] != gone]
        return ok({"comments": []})


def ids(*numbers: int) -> list[str]:
    return [f"t{number:03}" for number in numbers]


@pytest.mark.parametrize("read", ["t015", "t029"])
@pytest.mark.parametrize("gone", [[1], [1, 2, 3], [14, 15, 29, 30], list(range(12))])
async def test_no_task_is_missed_when_others_are_deleted(read: str, gone: list[int]) -> None:
    for delta in (False, True):
        fake = Moving(75, size=30)
        _, cursor = await fake.full()
        fake.after = {read: ids(*gone)}
        found, after = await fake.changes(cursor) if delta else await fake.full()
        assert {item_id.removeprefix("task:") for item_id in found} >= {
            row["id"] for row in fake.rows
        }
        assert after["full_at"] > 0, "nothing was missed, so no full pass is asked for"


async def test_new_tasks_in_front_repeat_and_do_not_hide() -> None:
    fake = Moving(70, size=30)
    first = await fake.page({})
    fake.rows = [fake._row("n1"), fake._row("n2"), *fake.rows]
    found = {item.provider_item_id for item in first.items}
    while first.has_more:
        first = await fake.page(first.next_cursor or {})
        found |= {item.provider_item_id for item in first.items}
    assert found >= {f"task:{row['id']}" for row in fake.rows[2:]}


@pytest.mark.parametrize("size", [30, 100])
async def test_a_full_pass_follows_when_the_place_is_lost(size: int) -> None:
    fake = Moving(75, size=size)
    _, cursor = await fake.full()
    fake.after = {"t039": ids(*range(40))}
    pages = [await fake.delta(cursor)]
    while pages[-1].has_more:
        pages.append(await fake.delta(pages[-1].next_cursor or {}))
    assert pages[-1].full_pass_needed


@pytest.mark.parametrize(
    "reply",
    [
        refuse(400),
        refuse(403),
        refuse(401, ECODE="ACCESS_1"),
        httpx.Response(200, content=b"x" * 9999),
    ],
)
async def test_a_task_without_readable_comments_is_listed_and_says_so(
    monkeypatch: pytest.MonkeyPatch, reply: httpx.Response
) -> None:
    fake = Fake()
    everything, _ = await fake.full()
    monkeypatch.setattr(client, "MAX_JSON_BYTES", 9000)
    item_id = f"task:{fake.service.first}"
    fake.replies[f"/task/{fake.service.first}/comment"] = reply
    found, _ = await fake.full()
    assert set(found) == set(everything)
    assert found[item_id].content_hash != everything[item_id].content_hash
    assert found[item_id].access == everything[item_id].access
    for _ in range(2):  # remembered, then read again
        text = (await fake.download(item_id))[0].decode()
        assert "The comments could not be read." in text and "It smokes" in text
    again, _ = await fake.full()
    assert again[item_id].content_hash == found[item_id].content_hash


async def test_a_task_that_is_refused_itself_is_not_gone() -> None:
    fake = Fake()
    everything, _ = await fake.full()
    first = fake.service.first
    file = next(key for key in everything if key.startswith(f"file:{first}:"))
    fake.replies[f"/task/{first}"] = refuse(400)
    fake.replies[f"/task/{first}/comment"] = refuse(400)
    fake.replies["/acls/effective"] = refuse(400)
    found, _ = await fake.full()
    assert found[f"task:{first}"].access == ItemAccess.unknown()
    assert file not in found and await fake.gone(file, f"task:{first}") == set()
    with pytest.raises(ConnectorContentError):
        await fake.download(file)


@pytest.mark.parametrize(
    ("reply", "error"),
    [(refuse(401), ConnectorAuthError), (refuse(500), ConnectorProviderUnavailableError)],
)
async def test_a_lost_sign_in_and_an_outage_end_the_run(
    reply: httpx.Response, error: type[Exception]
) -> None:
    fake = Fake()
    fake.replies[f"/task/{fake.service.first}/comment"] = reply
    with pytest.raises(error):
        await fake.full()
