"""Salesforce connector: hosts, settings, paging, errors, and the daily budget."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.salesforce import client as client_module
from app.domains.connectors.providers.salesforce.client import SalesforceClient
from app.domains.connectors.providers.salesforce.config import OBJECT_CHOICES, SalesforceConfig
from app.domains.connectors.providers.salesforce.plan import id_query, name_list
from app.domains.connectors.providers.salesforce.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.salesforce.registration import REGISTRATION
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from app.domains.connectors.services.setup_schema import current_settings, setup_fields
from tests.test_connector_salesforce_support import HOST, FakeOrg, call, credential

NEXT = "/services/data/v64.0/query/01g000000000001AAA-2000"


async def run_query(*answers: httpx.Response, **settings: Any) -> tuple[list[Any], list[str]]:
    waiting = list(answers)
    urls: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer placeholder-token"
        urls.append(str(request.url))
        return waiting.pop(0) if len(waiting) > 1 else waiting[0]

    config = SalesforceConfig.parse(credential(**settings))
    async with SalesforceClient(config, httpx.MockTransport(answer)) as client:
        return await client.query("SELECT Id FROM Case"), urls


def rows(*ids: str, total: int | None = None, following: Any = None) -> httpx.Response:
    body = {
        "totalSize": len(ids) if total is None else total,
        "done": following is None,
        "records": [{"Id": i} for i in ids],
    }
    return httpx.Response(200, json=body | ({"nextRecordsUrl": following} if following else {}))


# -- registration and settings ---------------------------------------------------------


def test_registration() -> None:
    assert default_provider_registry.require(PROVIDER_KEY) == REGISTRATION
    assert ADAPTER is not None
    assert REGISTRATION.oauth is not None
    assert REGISTRATION.oauth.default_scopes == ("api", "refresh_token")
    assert REGISTRATION.oauth.use_pkce
    assert not REGISTRATION.oauth.refresh_sends_scope
    assert REGISTRATION.reports_access
    # Setup asks for the address and nothing else.
    asked = [field.name for field in setup_fields(REGISTRATION) if field.step != "advanced"]
    assert asked == ["my_domain"]
    defaults = current_settings(REGISTRATION, {"my_domain": "acme"})
    config = SalesforceConfig.parse({**credential(), **defaults})
    assert (config.history_months, config.stop_percent) == (12, 60)


@pytest.mark.parametrize("name", ["acme", "acme--uat.sandbox", "a1.develop"])
def test_sign_in_host(name: str) -> None:
    oauth = REGISTRATION.oauth
    assert oauth is not None
    url = oauth.resolve_endpoint(oauth.token_endpoint, {"my_domain": name})
    assert url == f"https://{name}.my.salesforce.com/services/oauth2/token"


@pytest.mark.parametrize(
    "name", ["", "evil.com/", "acme.evil", "a@b", "-acme", "acme#", "ACME", "a.sandbox.evil"]
)
def test_bad_sign_in_host(name: str) -> None:
    oauth = REGISTRATION.oauth
    assert oauth is not None
    with pytest.raises(ValueError, match="my_domain"):
        oauth.resolve_endpoint(oauth.token_endpoint, {"my_domain": name})


@pytest.mark.parametrize(
    "address",
    [
        None,
        f"http://{HOST}",
        "https://evil.example.com",
        f"https://{HOST}.evil.com",
        f"https://evil.com/{HOST}",
        f"https://user@{HOST}",
        f"https://{HOST}:8443",
        f"https://{HOST}:port",
        f"https://{HOST}/path",
        f"https://{HOST}?a=1",
        f"https://{HOST}#a",
    ],
)
async def test_instance_must_be_salesforce(address: str | None) -> None:
    org = FakeOrg()
    with pytest.raises(ConnectorAuthError):
        await org.adapter().list_items(**call({}, credential(instance_url=address)))
    assert org.requests == []


def test_settings() -> None:
    config = SalesforceConfig.parse(
        credential(
            objects=["case", " ", "knowledge"], extra_fields=["Case.A__c", "Case.B", "Account.C"]
        )
    )
    assert config.objects == ("knowledge", "case")
    assert config.extra_fields == {"Case": ("A__c", "B"), "Account": ("C",)}
    assert (config.history_months, config.stop_percent) == (12, 60)
    assert "placeholder-token" not in repr(config)
    assert SalesforceConfig.parse(credential(objects=[])).objects == tuple(OBJECT_CHOICES)
    with pytest.raises(ConnectorAuthError):
        SalesforceConfig.parse(credential(access_token=None))


@pytest.mark.parametrize(
    "setting",
    [
        {"objects": ["user"]},
        {"objects": "case"},
        {"objects": [1]},
        {"extra_fields": ["Case.Subject, OwnerId FROM Case --"]},
        {"extra_fields": ["Owner.Name"]},
        {"history_months": -1},
        {"history_months": True},
        {"api_usage_stop_percent": 100},
    ],
)
def test_bad_settings(setting: dict[str, Any]) -> None:
    with pytest.raises(ConnectorContentError, match="setting"):
        SalesforceConfig.parse(credential(**setting))


def test_names_are_checked_before_they_reach_a_query() -> None:
    with pytest.raises(ConnectorContentError):
        name_list(["Case.Subject') OR (Id != '"])
    with pytest.raises(ConnectorContentError):
        id_query("Case WHERE", since=None, after="", limit=1)


# -- paging ---------------------------------------------------------------------------


async def test_query_follows_the_next_link() -> None:
    found, urls = await run_query(rows("1", total=2, following=NEXT), rows("2", total=2))
    assert [row["Id"] for row in found] == ["1", "2"]
    assert urls[1] == f"https://{HOST}{NEXT}"


@pytest.mark.parametrize(
    "link",
    [
        "https://evil.example.com/services/data/v64.0/query/01g000000000001AAA-2000",
        "//evil.example.com/services/data/v64.0/query/01g000000000001AAA-2000",
        "/services/data/v64.0/query/../../apexrest/x",
        7,
    ],
)
async def test_hostile_next_link(link: Any) -> None:
    with pytest.raises(ConnectorProviderUnavailableError, match="link"):
        await run_query(rows("1", following=link))


async def test_paging_that_does_not_end(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ConnectorProviderUnavailableError, match="does not end"):
        await run_query(rows("1", following=NEXT))
    monkeypatch.setattr(client_module, "_MAX_QUERY_PAGES", 1)
    with pytest.raises(ConnectorProviderUnavailableError, match="does not end"):
        await run_query(rows("1", following=NEXT), rows("1", following=NEXT.replace("20", "40")))


@pytest.mark.parametrize(
    "answer",
    [
        rows("1", total=3),
        httpx.Response(200, json={"done": True, "totalSize": 0}),
        httpx.Response(200, json={"records": [], "totalSize": 0}),
        httpx.Response(200, json=[]),
        httpx.Response(200, text="<html>"),
    ],
)
async def test_incomplete_answer(answer: httpx.Response) -> None:
    with pytest.raises(ConnectorProviderUnavailableError):
        await run_query(answer)


async def test_incomplete_resources() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    async with SalesforceClient(SalesforceConfig.parse(credential()), transport) as client:
        with pytest.raises(ConnectorProviderUnavailableError):
            await client.object_names()
        with pytest.raises(ConnectorProviderUnavailableError):
            await client.describe("Case")
        moment = client_module.datetime.fromisoformat("2026-01-01T00:00:00+00:00")
        with pytest.raises(ConnectorProviderUnavailableError):
            await client.deleted("Case", moment, moment)
        with pytest.raises(ConnectorContentError):
            await client.describe("../limits")


async def test_oversized_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "_MAX_RESPONSE_BYTES", 10)
    with pytest.raises(ConnectorContentError, match="too large"):
        await run_query(rows("1"))


# -- errors and budget ----------------------------------------------------------------


def error(status: int, code: str = "SOME_CODE", **headers: str) -> httpx.Response:
    body = [{"message": "secret detail", "errorCode": code}]
    return httpx.Response(status, json=body, headers=headers)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (error(401, "INVALID_SESSION_ID"), ConnectorAuthError),
        (error(403), ConnectorPermissionError),
        (error(400, "MALFORMED_QUERY"), ConnectorContentError),
        (error(404), ConnectorContentError),
        (error(503), ConnectorProviderUnavailableError),
        (httpx.Response(500, text="secret detail"), ConnectorProviderUnavailableError),
        (httpx.Response(302, headers={"Location": "https://evil.example.com"}), None),
        (error(400, "secret detail"), ConnectorContentError),
    ],
)
async def test_errors(answer: httpx.Response, expected: type[Exception] | None) -> None:
    # A redirect is not followed: the token stays on the one host.
    with pytest.raises(expected or ConnectorProviderUnavailableError) as caught:
        await run_query(answer)
    assert "secret detail" not in str(caught.value)
    assert "placeholder-token" not in str(caught.value)


async def test_rate_limits() -> None:
    with pytest.raises(ConnectorRateLimitError) as daily:
        await run_query(error(403, "REQUEST_LIMIT_EXCEEDED"))
    assert daily.value.retry_after_seconds == 3600
    with pytest.raises(ConnectorRateLimitError) as short:
        await run_query(error(429, **{"Retry-After": "7"}))
    assert short.value.retry_after_seconds == 7


async def test_connection_error() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("no route to secret detail")

    config = SalesforceConfig.parse(credential())
    async with SalesforceClient(config, httpx.MockTransport(fail)) as client:
        with pytest.raises(ConnectorProviderUnavailableError) as caught:
            await client.query("SELECT Id FROM Case")
    assert "secret detail" not in str(caught.value)


@pytest.mark.parametrize(
    ("header", "stops"),
    [
        ("api-usage=599/1000", False),
        ("api-usage=600/1000", True),
        ("api-usage=10/1000; per-app-api-usage=900/1000(appName=other)", False),
        ("per-app-api-usage=900/1000(appName=other)", False),
        ("", False),
    ],
)
async def test_daily_budget(header: str, stops: bool) -> None:
    answer = rows("1")
    answer.headers["Sforce-Limit-Info"] = header
    if stops:
        with pytest.raises(ConnectorRateLimitError) as caught:
            await run_query(answer)
        assert caught.value.retry_after_seconds == 3600
    else:
        assert len((await run_query(answer))[0]) == 1


async def test_no_request_follows_a_reached_budget() -> None:
    org = FakeOrg()
    org.usage = "api-usage=700/1000"
    with pytest.raises(ConnectorRateLimitError):
        await org.adapter().list_items(**call({}, credential()))
    assert len(org.requests) == 1
