"""Permissions of stored files are read again in batches."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.microsoft_sharepoint_onedrive.adapter import (
    MicrosoftSharePointOneDriveConnectorAdapter,
)
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_sharepoint_adapter_cov import _install

ANN = "aaaaaaaa-0000-4000-8000-000000000000"
READS: dict[str, Any] = {
    "value": [{"id": "1", "roles": ["read"], "grantedToV2": {"user": {"id": ANN}}}]
}
ANN_ONLY = ItemAccess.restricted([AccessPrincipal.user(ANN)])
CRED = {"access_token": "tok"}
Route = Callable[[httpx.Request], httpx.Response]


def _batch(answers: dict[str, dict[str, Any]], sizes: list[int] | None = None) -> Route:
    """Answers by item id, in another order than asked."""

    def handle(request: httpx.Request) -> httpx.Response:
        asked = json.loads(request.content)["requests"]
        if sizes is not None:
            sizes.append(len(asked))
        rows = [
            {"id": row["id"], **answers[row["url"].split("/")[4]]}
            for row in asked
            if row["url"].split("/")[4] in answers
        ]
        return httpx.Response(200, json={"responses": rows[::-1]})

    return handle


async def _check(*item_ids: str, **credential: Any) -> dict[str, ItemAccess]:
    return await MicrosoftSharePointOneDriveConnectorAdapter().fetch_item_access(
        provider_item_ids=item_ids, decrypted_credential={**CRED, **credential}
    )


async def test_each_file_gets_its_own_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = {
        "f1": {"status": 200, "body": READS},
        "gone": {"status": 404, "body": {}},
        "hidden": {"status": 403},
        "strange": {"status": 200, "body": {"value": "none"}},
        "down": {"status": 503, "body": {}},
        "odd": {"status": "200", "body": READS},
    }
    graph = _install(monkeypatch, {"/$batch": _batch(answers)})
    names = [*answers, "forgotten"]
    found = await _check(*(f"item:d1:{name}" for name in names), "drive:d1", "item:d1")
    closed = ItemAccess.unknown()
    # Without an answer: left out, so the stored readers stay until the next turn.
    assert found == {
        "item:d1:f1": ANN_ONLY,
        "item:d1:gone": closed,
        "item:d1:hidden": closed,
        "item:d1:strange": closed,
    }
    [batch] = [r for r in graph.requests if r.url.path.endswith("/$batch")]
    assert batch.method == "POST" and batch.headers["authorization"] == "Bearer tok"
    first = json.loads(batch.content)["requests"][0]
    assert first == {"id": "0", "method": "GET", "url": "/drives/d1/items/f1/permissions"}


async def test_at_most_twenty_in_one_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    names, sizes = [f"f{number}" for number in range(41)], list[int]()
    answers = {name: {"status": 200, "body": READS} for name in names}
    _install(monkeypatch, {"/$batch": _batch(answers, sizes)})
    found = await _check(*(f"item:d1:{name}" for name in names))
    assert sizes == [20, 20, 1] and set(found.values()) == {ANN_ONLY} and len(found) == 41


async def test_a_long_list_of_permissions_is_read_in_full(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {**READS, "@odata.nextLink": "https://graph.microsoft.com/v1.0/next"}
    routes = {
        "/$batch": _batch({"f1": {"status": 200, "body": body}}),
        "/drives/d1/items/f1/permissions": READS,
    }
    graph = _install(monkeypatch, routes)
    assert await _check("item:d1:f1") == {"item:d1:f1": ANN_ONLY}
    assert any(r.url.path.endswith("/f1/permissions") for r in graph.requests)


async def test_trouble_is_passed_on(monkeypatch: pytest.MonkeyPatch) -> None:
    for answer, error in (
        ({"status": 429, "headers": {"Retry-After": "9"}}, ConnectorRateLimitError),
        ({"status": 429}, ConnectorRateLimitError),
        ({"status": 401}, ConnectorAuthError),
    ):
        _install(monkeypatch, {"/$batch": _batch({"f1": answer})})
        with pytest.raises(error):
            await _check("item:d1:f1")
    for body in ({}, {"responses": "none"}):
        _install(monkeypatch, {"/$batch": body})
        with pytest.raises(ConnectorProviderUnavailableError):
            await _check("item:d1:f1")
    _install(monkeypatch, {"/$batch": {"responses": ["text"]}})
    assert await _check("item:d1:f1") == {}


async def test_a_connection_that_reads_no_permissions_asks_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _install(monkeypatch, {})
    assert await _check("item:d1:f1", permission_import_behavior="none") == {}
    assert graph.requests == []
