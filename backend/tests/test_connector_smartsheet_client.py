"""Smartsheet: the HTTP client, its errors, and the addresses it accepts."""

from __future__ import annotations

import httpx
import pytest

from app.domains.connectors.providers.smartsheet.client import (
    SmartsheetNoAccessError,
    SmartsheetNotFoundError,
    is_file_url,
    smartsheet_client,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.connector_simulation.providers.smartsheet import PLAN
from tests.test_connector_smartsheet import Account


@pytest.mark.parametrize(
    ("status", "code", "error"),
    [
        (401, 1003, ConnectorAuthError),
        (403, 1002, ConnectorAuthError),
        (403, 4008, ConnectorPermissionError),
        (403, 1004, SmartsheetNoAccessError),
        (404, 1006, SmartsheetNotFoundError),
        (429, 4003, ConnectorRateLimitError),
        (500, 4000, ConnectorProviderUnavailableError),
        (400, 4004, ConnectorProviderUnavailableError),
        (302, 0, ConnectorProviderUnavailableError),
        (408, 0, ConnectorProviderUnavailableError),
        (400, 1008, ConnectorPermissionError),
    ],
)
async def test_errors(status: int, code: int, error: type[Exception]) -> None:
    account = Account()
    account.fail("/me", status, code, headers={"location": "https://evil.example/x"})
    async with smartsheet_client(account.credential, account.adapter._transport) as client:
        with pytest.raises(error) as caught:
            await client.get("/me")
    assert "access-alpha" not in str(caught.value)
    assert len(account.calls) == 1


async def test_unreadable_answers_and_lists(monkeypatch: pytest.MonkeyPatch) -> None:
    account = Account()
    async with smartsheet_client(account.credential, account.adapter._transport) as client:
        for content in (b"<html>", b"[1]"):
            account.faults["/me"] = lambda content=content: httpx.Response(200, content=content)
            with pytest.raises(ConnectorProviderUnavailableError):
                await client.get("/me")
        account.faults["/me"] = lambda: httpx.Response(500, content=b"[1]")
        with pytest.raises(ConnectorProviderUnavailableError):
            await client.get("/me")
        account.faults["/me"] = lambda: httpx.Response(200, json={"data": []})
        with pytest.raises(ConnectorProviderUnavailableError, match="where a list ends"):
            await client.numbered("/me")
        account.faults["/me"] = lambda: httpx.Response(200, json={"data": [], "totalPages": 10**9})
        monkeypatch.setattr("app.domains.connectors.providers.smartsheet.client.MAX_PAGES", 2)
        with pytest.raises(ConnectorProviderUnavailableError, match="does not end"):
            await client.numbered("/me")
        for key in ("same", 5):
            account.faults["/me"] = lambda key=key: httpx.Response(
                200, json={"data": [], "lastKey": key}
            )
            with pytest.raises(ConnectorProviderUnavailableError, match="repeats"):
                await client.keyed("/me")
        keys = iter("abc")
        account.faults["/me"] = lambda: httpx.Response(
            200, json={"data": [], "lastKey": next(keys)}
        )
        with pytest.raises(ConnectorProviderUnavailableError, match="does not end"):
            await client.keyed("/me")
        monkeypatch.setattr(
            "app.domains.connectors.providers.smartsheet.client.MAX_ANSWER_BYTES", 3
        )
        with pytest.raises(ConnectorContentError, match="larger"):
            await client.get("/me")

        def broken() -> httpx.Response:
            raise httpx.ConnectError("down")

        account.faults["/me"] = broken
        with pytest.raises(ConnectorProviderUnavailableError, match="reached"):
            await client.get("/me")


@pytest.mark.parametrize(
    "url",
    [
        None,
        "http://s3.amazonaws.com/x",
        "https://evil.example/x",
        "https://s3.amazonaws.com.evil.example/x",
        "https://u:p@s3.amazonaws.com/x",
        "https://s3.amazonaws.com:8443/x",
        "https://[",
        "https://a\x00b",
    ],
)
async def test_a_file_address_that_is_not_expected(url: str | None) -> None:
    assert not is_file_url(url)
    account = Account()
    async with smartsheet_client(account.credential, account.adapter._transport) as client:
        with pytest.raises(ConnectorContentError):
            await client.download(url, 10)
    assert not account.calls


@pytest.mark.parametrize(
    ("status", "error"),
    [(302, ConnectorContentError), (503, ConnectorProviderUnavailableError)],
)
async def test_file_downloads_that_fail(status: int, error: type[Exception]) -> None:
    account = Account()
    ticket = f"ticket.alpha.{account.service.price}"
    account.faults[ticket] = lambda: httpx.Response(status, headers={"location": "https://x.y/"})
    with pytest.raises(error):
        await account.text(f"file:{PLAN}:{account.service.price}")
