"""Miro: a board whose answer cannot be used stops nothing and removes nothing."""

from __future__ import annotations

from typing import Any

import pytest

from app.domains.connectors.providers.miro import client
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    MissingItem,
)
from tests.test_connector_miro import BOARD, Miro, adapter, board, credential, delta, download, item
from tests.test_connector_miro import listed as listed_page

OTHER = "uXjBoard2="
PATH, ITEMS = f"/v2/boards/{OTHER}", f"/v2/boards/{OTHER}/items"
DOCUMENT = f"{PATH}/documents/55"
FILE = f"file:{OTHER}:55"
CRED = credential(boards=[OTHER, BOARD])
LARGE = b"x" * 3000


def account() -> Miro:
    document = item("55", "document", title="Notes.pdf")
    # The answer about one document need not repeat its kind.
    alone = {name: value for name, value in document.items() if name != "type"}
    return Miro(**{PATH: board(OTHER), ITEMS: {"data": [document]}, DOCUMENT: alone})


async def full(service: Miro, cred: dict[str, Any] = CRED) -> tuple[dict[str, Any], dict[str, Any]]:
    found: dict[str, Any] = {}
    cursor: dict[str, Any] = {}
    while cursor.get("phase") != "done":
        page = await listed_page(adapter(service), cred, cursor)
        found |= {entry.provider_item_id: entry for entry in page.items}
        cursor = page.next_cursor
    return found, cursor


async def changes(service: Miro, cursor: dict[str, Any]) -> tuple[dict[str, bool], dict[str, Any]]:
    """Whether each named item is gone, and the next cursor."""
    found: dict[str, bool] = {}
    more = True
    while more:
        page = await delta(adapter(service), CRED, cursor)
        found |= {entry.provider_item_id: entry.is_deleted for entry in page.items}
        cursor, more = page.next_cursor, page.has_more
    return found, cursor


async def gone(service: Miro, *ids: str, **settings: Any) -> set[str]:
    return await adapter(service).find_gone(
        items=[MissingItem(item_id, "attachment") for item_id in ids],
        provider_source_id=None,
        decrypted_credential={**CRED, **settings},
    )


@pytest.mark.parametrize("answer", [400, 422, LARGE])
async def test_a_board_that_is_refused_stays_known(
    monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    monkeypatch.setattr(client, "MAX_ANSWER_BYTES", 2000)
    service = account()
    everything, cursor = await full(service)
    assert FILE in everything
    service.answers[PATH] = answer
    found, _ = await full(service)
    assert set(found) == {f"board:{BOARD}"}
    assert await gone(service, f"board:{OTHER}", FILE) == set()
    found_now, after = await changes(service, cursor)
    assert found_now == {f"board:{BOARD}": False}
    del service.answers[PATH]
    found_now, _ = await changes(service, after)
    assert found_now == {f"board:{BOARD}": False, f"board:{OTHER}": True, FILE: True}


@pytest.mark.parametrize("answer", [400, LARGE])
async def test_a_board_without_readable_content_keeps_its_text_and_files(
    monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    monkeypatch.setattr(client, "MAX_ANSWER_BYTES", 2000)
    service = account()
    everything, cursor = await full(service)
    service.answers[ITEMS] = answer
    marked = (await full(service))[0][f"board:{OTHER}"]
    assert marked.content_hash != everything[f"board:{OTHER}"].content_hash
    assert marked.access is not None and marked.access != ItemAccess.unknown()
    assert (await full(service))[0][f"board:{OTHER}"].content_hash == marked.content_hash
    found, _ = await changes(service, cursor)
    assert found == {f"board:{OTHER}": False, f"board:{BOARD}": False}
    with pytest.raises(ConnectorContentError):
        await download(adapter(service), f"board:{OTHER}", boards=[OTHER])


async def test_what_is_gone_is_told_from_what_cannot_be_read() -> None:
    service = account()
    board_id = f"board:{OTHER}"
    assert await gone(service, board_id, FILE) == set()
    assert await gone(service, board_id, FILE, include_documents=False) == {FILE}
    assert await gone(service, board_id, FILE, boards=[BOARD]) == {board_id, FILE}
    service.answers[DOCUMENT] = item("55", "document", title="Notes.exe")
    assert await gone(service, FILE) == {FILE}
    service.answers[DOCUMENT] = 404
    assert await gone(service, FILE) == {FILE}
    service.answers[DOCUMENT] = 400
    assert await gone(service, FILE) == set()
    service.answers[PATH] = 403
    assert await gone(service, board_id) == {board_id}
    service.answers[PATH] = 503
    with pytest.raises(ConnectorProviderUnavailableError):
        await gone(service, board_id)


async def test_refusals_everywhere_and_a_lost_sign_in_end_the_run() -> None:
    service = account()
    service.answers |= {PATH: 400, f"/v2/boards/{BOARD}": 400}
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        await full(service)
    service.answers[PATH] = 401
    with pytest.raises(ConnectorAuthError):
        await full(service)
