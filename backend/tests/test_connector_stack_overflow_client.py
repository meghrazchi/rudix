"""Stack Overflow Internal: addresses, settings, limits, errors and hostile answers."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from app.core import egress_guard
from app.domains.connectors.providers.stack_overflow import client as client_module
from app.domains.connectors.providers.stack_overflow import content as content_module
from app.domains.connectors.providers.stack_overflow import directory as directory_module
from app.domains.connectors.providers.stack_overflow import normalizer as normalizer_module
from app.domains.connectors.providers.stack_overflow import walker as walker_module
from app.domains.connectors.providers.stack_overflow.config import parse_account, parse_settings
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    MissingItem,
)
from tests.test_connector_stack_overflow_support import (
    TOKEN,
    FakeStack,
    answer,
    credential,
    full,
    post,
)


@pytest.fixture
def stack() -> FakeStack:
    return FakeStack()


@pytest.mark.parametrize(
    ("address", "host", "path"),
    [
        ("https://stackoverflowteams.com/c/acme/", "api.stackoverflowteams.com", "/v3/teams/acme"),
        ("https://stackoverflow.com/c/acme", "api.stackoverflowteams.com", "/v3/teams/acme"),
        (
            "https://api.stackoverflowteams.com/v3/teams/acme",
            "api.stackoverflowteams.com",
            "/v3/teams/acme",
        ),
        ("https://Acme.stackenterprise.co", "acme.stackenterprise.co", "/api/v3"),
        (
            "https://acme.stackenterprise.co/c/inner",
            "acme.stackenterprise.co",
            "/api/v3/teams/inner",
        ),
        ("https://qa.example.com/", "qa.example.com", "/api/v3"),
    ],
)
def test_addresses(address: str, host: str, path: str) -> None:
    account = parse_account(credential(address))

    assert (account.api_host, account.api_path) == (host, path)
    assert TOKEN not in repr(account)


@pytest.mark.parametrize(
    "address",
    [
        "",
        "https://[",
        "http://stackoverflowteams.com/c/acme",
        "https://stackoverflowteams.com",
        "https://api.stackoverflowteams.com/v3",
        "https://stackoverflow.com",
        "https://stackoverflow.com/questions",
        "https://meta.stackoverflow.com",
        "https://math.stackexchange.com",
        "https://superuser.com",
        "https://evil.stackoverflowteams.com",
        "https://stackenterprise.co",
        "https://a.b.stackenterprise.co",
        "https://acme.stackenterprise.co/admin",
        "https://acme.stackenterprise.co/c/../x",
        "https://acme.stackenterprise.co:8443",
        "https://user@acme.stackenterprise.co",
        "https://:pw@acme.stackenterprise.co",
        "https://acme.stackenterprise.co?x=1",
        "https://acme.stackenterprise.co#x",
        "https://127.0.0.1",
        "https://localhost",
        "https://intranet",
        "https://app.localhost",
    ],
)
def test_bad_addresses(address: str) -> None:
    with pytest.raises(ConnectorPermissionError):
        parse_account(credential(address))


def test_bad_token_and_settings() -> None:
    with pytest.raises(ConnectorAuthError):
        parse_account({"service_account_json": {"token": "a b"}})
    with pytest.raises(ConnectorAuthError):
        parse_account({})
    with pytest.raises(ConnectorPermissionError):
        parse_settings(credential(include_articles="yes"))


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (401, {}, ConnectorAuthError),
        (403, {}, ConnectorPermissionError),
        (404, {}, ConnectorPermissionError),
        (500, {}, ConnectorProviderUnavailableError),
        (302, {}, ConnectorProviderUnavailableError),
        (200, b"<html>", ConnectorProviderUnavailableError),
        (200, [], ConnectorProviderUnavailableError),
        (200, {"items": [{"id": "1"}], "totalPages": 1}, ConnectorProviderUnavailableError),
        (200, {"items": None, "totalPages": 1}, ConnectorProviderUnavailableError),
    ],
)
async def test_list_errors(stack: FakeStack, status: int, body: Any, error: type) -> None:
    stack.faults["/questions"] = (status, {"location": "https://evil.example.com/"}, body)

    with pytest.raises(error):
        await full(stack.adapter(), credential())

    assert {request.url.host for request in stack.requests} == {"api.stackoverflowteams.com"}


async def test_missing_plan_feature_names_the_setting(stack: FakeStack) -> None:
    stack.faults["/articles"] = (404, {}, {})

    with pytest.raises(ConnectorPermissionError, match="Turn off 'Articles'"):
        await full(stack.adapter(), credential())


async def test_team_not_found_and_odd_me(stack: FakeStack) -> None:
    stack.faults["/users/me"] = (404, {}, {})
    with pytest.raises(ConnectorPermissionError, match="team was not found"):
        await full(stack.adapter(), credential())
    stack.faults["/users/me"] = (200, {}, {"name": "x"})
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(stack.adapter(), credential())


async def test_network_error_and_large_answer(
    stack: FakeStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    adapter = stack.adapter()
    adapter._transport = httpx.MockTransport(fail)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(adapter, credential())
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 10)
    with pytest.raises(ConnectorContentError):
        await full(stack.adapter(), credential())


@pytest.mark.parametrize(
    ("headers", "seconds"),
    [
        ({"retry-after": "7"}, 7),
        ({"x-burst-throttle-calls-left": "0", "x-burst-throttle-seconds-until-full": "2"}, 2),
        (
            {
                "x-token-bucket-calls-left": "9",
                "x-token-bucket-seconds-until-next-refill": "5",
                "x-rate-limit-calls-left": "0",
                "x-rate-limit-seconds-until-reset": "3600",
            },
            3600,
        ),
        ({"x-token-bucket-calls-left": "0"}, 60),
    ],
)
async def test_rate_limits(stack: FakeStack, headers: dict[str, str], seconds: int) -> None:
    stack.faults["/questions"] = (429, headers, {})

    with pytest.raises(ConnectorRateLimitError) as caught:
        await full(stack.adapter(), credential())

    assert caught.value.retry_after_seconds == seconds


async def test_short_pause_after_a_burst(stack: FakeStack, monkeypatch: pytest.MonkeyPatch) -> None:
    waited: list[float] = []

    async def sleep(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    stack.headers = {
        "x-burst-throttle-calls-left": "0",
        "x-burst-throttle-seconds-until-full": "90",
    }

    await full(stack.adapter(), credential())

    assert waited
    assert set(waited) == {client_module.MAX_PAUSE_SECONDS}


async def test_custom_domain_goes_to_the_checked_address(
    stack: FakeStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def resolve(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    monkeypatch.setattr(egress_guard, "_resolver", resolve)

    items, _ = await full(stack.adapter(), credential("https://qa.example.com"))

    assert items["question:1"].source_url == "https://qa.example.com/questions/1"
    for request in stack.requests:
        assert request.url.host == "93.184.216.34"
        assert request.headers["host"] == "qa.example.com"
        assert request.extensions["sni_hostname"] == "qa.example.com"


@pytest.mark.parametrize(
    ("addresses", "error"),
    [
        (["10.0.0.1"], ConnectorPermissionError),
        ([], ConnectorProviderUnavailableError),
    ],
)
async def test_custom_domain_refused(
    stack: FakeStack, monkeypatch: pytest.MonkeyPatch, addresses: list[str], error: type
) -> None:
    async def resolve(host: str, port: int) -> list[str]:
        return addresses

    monkeypatch.setattr(egress_guard, "_resolver", resolve)

    with pytest.raises(error):
        await full(stack.adapter(), credential("https://qa.example.com"))

    assert stack.requests == []


async def test_ipv6_address_is_bracketed(monkeypatch: pytest.MonkeyPatch) -> None:
    async def resolve(host: str, port: int) -> list[str]:
        return ["2606:4700:4700::1111"]

    monkeypatch.setattr(egress_guard, "_resolver", resolve)

    base, _, _ = await client_module._pinned(parse_account(credential("https://qa.example.com")))

    assert base == "https://[2606:4700:4700::1111]"


async def test_web_address_of_another_host_is_not_kept(stack: FakeStack) -> None:
    stack.questions[0]["webUrl"] = "https://evil.example.com/questions/1"
    stack.questions[1]["webUrl"] = "https://stackoverflowteams.com/c/acme/questions/2/second"

    items, _ = await full(stack.adapter(), credential())

    assert items["question:1"].source_url == "https://stackoverflowteams.com/c/acme/questions/1"
    assert items["question:2"].source_url.endswith("/questions/2/second")


async def test_repeated_page_and_limits(stack: FakeStack, monkeypatch: pytest.MonkeyPatch) -> None:
    stack.faults["/questions"] = (200, {}, {"items": stack.questions[:1], "totalPages": 99})
    with pytest.raises(ConnectorProviderUnavailableError, match="repeats"):
        await full(stack.adapter(), credential())
    stack.faults.clear()
    monkeypatch.setattr(walker_module, "MAX_LIST_PAGES", 1)
    with pytest.raises(ConnectorProviderUnavailableError, match="too many pages"):
        await full(stack.adapter(), credential())
    monkeypatch.setattr(walker_module, "MAX_LIST_PAGES", 100)
    monkeypatch.setattr(walker_module, "MAX_ITEMS", 1)
    with pytest.raises(ConnectorProviderUnavailableError, match="more items"):
        await full(stack.adapter(), credential())


async def test_too_many_answers_or_members(
    stack: FakeStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(content_module, "MAX_ANSWERS", 1)
    stack.answers[1] = [answer(11, "a"), answer(12, "b")]
    items, cursor = await full(stack.adapter(), credential())
    assert cursor["known"]["question:1"] == ""

    monkeypatch.setattr(directory_module, "MAX_USER_PAGES", 1)
    group = items["question:2"].access.readers[0].provider_id
    with pytest.raises(ConnectorProviderUnavailableError, match="too many members"):
        await stack.adapter().fetch_group_members(
            group_ids=[group], decrypted_credential=credential()
        )
    stack.users = []
    stack.faults["/users/me"] = (200, {}, {"id": 1})
    with pytest.raises(ConnectorProviderUnavailableError, match="no members"):
        await stack.adapter().fetch_group_members(
            group_ids=[group], decrypted_credential=credential()
        )


async def test_other_record_for_an_id(stack: FakeStack) -> None:
    stack.faults["/questions/2"] = (200, {}, post(3, "Third"))

    with pytest.raises(ConnectorProviderUnavailableError, match="another record"):
        await stack.adapter().find_gone(
            items=[MissingItem("question:2", "thread", None)],
            provider_source_id=None,
            decrypted_credential=credential(),
        )


async def test_drafts_and_deleted_posts_are_left_out(stack: FakeStack) -> None:
    stack.articles = [post(5, "Draft", state="draft"), post(6, "Gone", isDeleted=True)]
    stack.questions[0]["isDeleted"] = True

    items, _ = await full(stack.adapter(), credential())

    assert set(items) == {"question:2", "question:3", "collection:7"}


def test_long_text_is_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(normalizer_module, "MAX_TEXT_CHARS", 20)

    text = normalizer_module.collection_text({"id": 1, "description": "x" * 50})

    assert text.endswith("\n[truncated]\n")
    assert len(text) == 20 + len("\n[truncated]\n")
