"""Trello connector: chosen boards that the account of the token cannot open."""

from __future__ import annotations

import httpx
import pytest

from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)
from tests.connector_simulation.providers.trello import DEALS, HANDBOOK, ROADMAP
from tests.test_connector_trello import Harness

CLOSED = [
    httpx.Response(401, text="unauthorized permission requested"),
    httpx.Response(401, text="unauthorized"),
    httpx.Response(403),
]


def refuse(trello: Harness, response: httpx.Response, *boards: str) -> None:
    """These boards, and nothing else, get ``response``."""
    paths = {f"/1/boards/{board}" for board in boards}
    trello.hook = lambda request: response if request.url.path in paths else None


@pytest.mark.parametrize("kind", ["list_items", "delta_sync"])
@pytest.mark.parametrize("response", CLOSED)
@pytest.mark.parametrize("board", [ROADMAP, DEALS, HANDBOOK])
async def test_one_closed_board_does_not_stop_the_others(
    kind: str, response: httpx.Response, board: str
) -> None:
    trello = Harness()
    refuse(trello, response, board)
    items = await trello.pass_(kind)
    boards = {item.metadata["board_id"] for item in items.values()}
    assert boards == {ROADMAP, DEALS, HANDBOOK} - {board}


@pytest.mark.parametrize("response", [*CLOSED, httpx.Response(404, text="not found")])
@pytest.mark.parametrize("kind", ["list_items", "delta_sync"])
async def test_no_board_that_opens_is_an_error(kind: str, response: httpx.Response) -> None:
    trello = Harness()
    refuse(trello, response, ROADMAP, DEALS, HANDBOOK)
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        await trello.pass_(kind)


async def test_a_token_that_dies_during_the_pass_is_no_closed_board() -> None:
    trello = Harness()
    first = await trello.adapter.list_items(**trello.call())
    assert first.items and first.has_more
    trello.hook = lambda request: httpx.Response(401, text="unauthorized permission requested")
    with pytest.raises(ConnectorAuthError):
        await trello.adapter.list_items(**trello.call(cursor=first.next_cursor))


async def test_a_board_that_is_not_available_now_stops_the_pass() -> None:
    trello = Harness()
    refuse(trello, httpx.Response(503), DEALS)
    with pytest.raises(ConnectorProviderUnavailableError):
        await trello.pass_()
