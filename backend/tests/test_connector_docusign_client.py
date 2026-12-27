"""DocuSign connector: hosts, errors, call limits, settings, and who can read."""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.docusign import client as client_module
from app.domains.connectors.providers.docusign.access import envelope_access
from app.domains.connectors.providers.docusign.account import Account
from app.domains.connectors.providers.docusign.client import checked_api_base
from app.domains.connectors.providers.docusign.config import parse_settings
from app.domains.connectors.providers.docusign.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from app.domains.connectors.services.setup_schema import SettingsError, checked_changes
from tests.test_connector_docusign_fake import (
    ACCOUNT,
    HOST,
    ME,
    FakeDocuSign,
    call,
    envelope,
    full_pass,
    guid,
    recipient,
)

# -- hosts -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "http://eu.docusign.net",
        "https://docusign.net",
        "https://a.b.docusign.net",
        "https://eu.docusign.net.evil.test",
        "https://evildocusign.net",
        "https://evil.test/.docusign.net",
        "https://evil.test#.docusign.net",
        "https://me@eu.docusign.net",
        "https://eu.docusign.net:8443",
        "https://eu.docusign.net/path",
        "https://eu.docusign.net\n",
        "https://-eu.docusign.net",
        "https://169.254.169.254",
    ],
)
async def test_a_foreign_api_address_never_gets_the_token(value: Any) -> None:
    with pytest.raises(ConnectorPermissionError):
        checked_api_base(value)
    fake = FakeDocuSign(envelope(1))
    fake.user["accounts"][1]["base_uri"] = value
    with pytest.raises(ConnectorPermissionError):
        await full_pass(fake.adapter())
    assert fake.paths() == ["userinfo"]


def test_docusign_addresses_are_accepted() -> None:
    for value in ("https://www.docusign.net", "https://NA3-b.docusign.net/"):
        assert checked_api_base(value) == value.lower().rstrip("/")


async def test_a_redirect_is_not_followed() -> None:
    fake = FakeDocuSign()
    fake.replies["envelopes"] = httpx.Response(302, headers={"location": "https://evil.test/"})
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake.adapter())
    assert {request.url.host for request in fake.requests} == {"account.docusign.com", HOST}


# -- account and settings --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"accounts": None}, ConnectorProviderUnavailableError),
        ({"accounts": []}, ConnectorPermissionError),
        ({"sub": None}, ConnectorProviderUnavailableError),
        (
            {"accounts": [{"account_id": "../x", "is_default": "true"}]},
            ConnectorProviderUnavailableError,
        ),
    ],
)
async def test_unusable_account(change: dict[str, Any], error: type[Exception]) -> None:
    fake = FakeDocuSign()
    fake.user.update(change)
    with pytest.raises(error):
        await full_pass(fake.adapter())


async def test_an_account_of_somebody_else_is_refused() -> None:
    with pytest.raises(ConnectorPermissionError, match="cannot use"):
        await full_pass(FakeDocuSign().adapter(), account_id=guid(1))


async def test_a_person_without_an_address() -> None:
    fake = FakeDocuSign(envelope(1, sender=None))
    fake.user["email"] = None
    items, _ = await full_pass(fake.adapter())
    assert items[0].access.mode is ItemAccessMode.unknown


@pytest.mark.parametrize(
    "config",
    [
        {"history_months": 0},
        {"history_months": 241},
        {"history_months": "12"},
        {"history_months": True},
        {"account_id": "42"},
    ],
)
def test_bad_settings(config: dict[str, Any]) -> None:
    with pytest.raises(ConnectorPermissionError):
        parse_settings(config)


def test_the_setup_page_checks_the_account_id() -> None:
    for value in ("", ACCOUNT):
        checked_changes(REGISTRATION, {"account_id": value})
    with pytest.raises(SettingsError):
        checked_changes(REGISTRATION, {"account_id": f"{ACCOUNT}/x"})


# -- errors and limits -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ConnectorAuthError),
        (403, ConnectorPermissionError),
        (404, ConnectorContentError),
        (400, ConnectorContentError),
        (408, ConnectorProviderUnavailableError),
        (204, ConnectorProviderUnavailableError),
        (500, ConnectorProviderUnavailableError),
        (503, ConnectorProviderUnavailableError),
    ],
)
async def test_statuses(status: int, error: type[Exception]) -> None:
    fake = FakeDocuSign()
    fake.replies["envelopes"] = httpx.Response(status, json=["simulated"])
    with pytest.raises(error):
        await full_pass(fake.adapter())


async def test_connection_error_and_missing_token() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("simulated", request=request)

    fake = FakeDocuSign()
    fake.replies["envelopes"] = broken
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake.adapter())
    with pytest.raises(ConnectorAuthError):
        await full_pass(fake.adapter(), access_token=" ")


@pytest.mark.parametrize("content", [b"", b"[]", b"<html>"])
async def test_unreadable_answer(content: bytes) -> None:
    fake = FakeDocuSign()
    fake.replies["envelopes"] = httpx.Response(200, content=content)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake.adapter())


async def test_too_large_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeDocuSign()
    monkeypatch.setattr(client_module, "MAX_DOCUMENT_BYTES", 5)
    download = {"mime_type": None, "decrypted_credential": call({})["decrypted_credential"]}
    item = f"document:{guid(1)}:1"
    assert await fake.adapter().download_file_content(provider_item_id=item, **download) is None
    monkeypatch.setattr(client_module, "MAX_JSON_BYTES", 5)
    with pytest.raises(ConnectorProviderUnavailableError, match="too large"):
        await full_pass(fake.adapter())


async def waits(reply: httpx.Response) -> int:
    fake = FakeDocuSign()
    fake.replies["envelopes"] = reply
    with pytest.raises(ConnectorRateLimitError) as caught:
        await full_pass(fake.adapter())
    return caught.value.retry_after_seconds


async def test_limits_say_how_long_to_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "time", lambda: 3600.0 * 1000 + 600)
    reset = {"X-RateLimit-Reset": str(3600 * 1000 + 700)}
    hourly = {"errorCode": "HOURLY_APIINVOCATION_LIMIT_EXCEEDED"}
    assert await waits(httpx.Response(429, headers=reset, json=hourly)) == 100
    # Before the rollout of 2026 the status was 400.
    assert await waits(httpx.Response(400, json=hourly)) == 3000
    burst = {"errorCode": "Burst_Envelope_Polling_Limit_Exceeded"}
    assert await waits(httpx.Response(400, json=burst)) == 30
    assert await waits(httpx.Response(429, headers={"Retry-After": "7"}, content=b"x")) == 7
    assert await waits(httpx.Response(444, headers={"X-RateLimit-Reset": "1"})) == 3000


async def test_calls_stop_before_the_hourly_limit() -> None:
    fake = FakeDocuSign(envelope(1), envelope(2))
    adapter = fake.adapter()
    fake.headers = {"X-RateLimit-Limit": "3000", "X-RateLimit-Remaining": "1000"}
    await full_pass(adapter)
    fake.headers["X-RateLimit-Remaining"] = "149"
    fake.requests.clear()
    with pytest.raises(ConnectorRateLimitError):
        await full_pass(adapter, page_size=1)
    assert fake.paths() == ["envelopes"], "nothing is asked after the warning"
    # Another connection is not held up.
    fake.headers = {}
    items, _ = await full_pass(adapter, connection_scope="another:connection")
    assert len(items) == 4


# -- who can read --------------------------------------------------------------------------------

ME_ACCOUNT = Account(ACCOUNT, f"https://{HOST}", ME, "me@example.test")


def readers(row: dict[str, Any], recipients: dict[str, Any] | None) -> set[str | None]:
    access = envelope_access(ME_ACCOUNT, row, recipients)
    return {reader.email for reader in access.readers}


def test_sender_and_mailed_recipients_can_read() -> None:
    people = {
        "signers": [recipient(1, deliveryMethod="Email", identityVerification={})],
        "carbonCopies": [recipient(2, excludedDocuments=[], clientUserId=None)],
        "certifiedDeliveries": [recipient(3, identityVerification={"workflowId": ""}), "odd"],
        "agents": [recipient(4)],
        "inPersonSigners": [recipient(5)],
    }
    assert readers(envelope(1), people) == {
        *(f"p{number}@example.test" for number in (1, 2, 3)),
        "me@example.test",
    }


@pytest.mark.parametrize(
    "condition",
    [
        {"clientUserId": "7"},
        {"embeddedRecipientStartURL": "SIGN_AT_DOCUSIGN"},
        {"accessCode": "placeholder"},
        {"requireIdLookup": "true"},
        {"idCheckConfigurationName": "Phone Auth $"},
        {"phoneAuthentication": {"recipMayProvideNumber": "true"}},
        {"identityVerification": {"workflowId": "w"}},
        {"identityVerification": "odd"},
        {"signingGroupId": "5"},
        {"excludedDocuments": ["2"]},
        {"autoRespondedReason": "bounced"},
        {"deliveryMethod": "SMS"},
        {"status": "delivered"},
        {"email": None},
        {"email": "no address"},
        {"email": "x" * 320 + "@example.test"},
        {"userId": None},
        {"userId": " "},
        {"userId": "x" * 256},
    ],
)
def test_an_unproven_recipient_cannot_read(condition: dict[str, Any]) -> None:
    people = {"signers": [recipient(1, **condition)]}
    assert readers(envelope(1), people) == {"me@example.test"}


@pytest.mark.parametrize("visibility", ["true", None, ""])
def test_document_visibility_leaves_recipients_out(visibility: str | None) -> None:
    row = envelope(1, enforceSignerVisibility=visibility)
    assert readers(row, {"signers": [recipient(1)]}) == {"me@example.test"}


def test_an_envelope_of_somebody_else_names_only_its_sender() -> None:
    row = envelope(1, sender={"userId": guid(9), "email": "ben@example.test"})
    assert readers(row, {"signers": [recipient(1)]}) == {"me@example.test", "ben@example.test"}


async def test_refused_recipients_mean_unknown() -> None:
    assert envelope_access(ME_ACCOUNT, envelope(1), None) == ItemAccess.unknown()
    for status in (400, 403):
        fake = FakeDocuSign(envelope(1))
        fake.replies["recipients"] = httpx.Response(status)
        items, _ = await full_pass(fake.adapter())
        assert len(items) == 2
        assert {item.access.mode for item in items} == {ItemAccessMode.unknown}
