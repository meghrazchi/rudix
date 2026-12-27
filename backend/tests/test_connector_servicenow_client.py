"""ServiceNow settings, encoded queries, HTTP errors, and text."""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.servicenow import normalizer
from app.domains.connectors.providers.servicenow.client import ServiceNowClient, TablePage
from app.domains.connectors.providers.servicenow.html_text import html_to_text
from app.domains.connectors.providers.servicenow.query import (
    Condition,
    display_of,
    equals,
    one_of,
    parse_time,
    value_of,
)
from app.domains.connectors.providers.servicenow.settings import parse_settings
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_servicenow_fake import credential, sid


@pytest.mark.parametrize(
    "bad",
    [
        {"instance": "evil.com/"},
        {"instance": "acme\n"},
        {"instance": None},
        {"access_token": ""},
        {"access_token": None},
        {"tables": ["sys_user"]},
        {"tables": "incident"},
        {"tables": [1]},
        {"knowledge_base_ids": ["a^ORb"]},
        {"knowledge_base_ids": [sid(n) for n in range(201)]},
        {"history_months": 0},
        {"history_months": True},
        {"ticket_fields": ["work_notes"]},
        {"include_comments": "yes"},
        {"ticket_reader_roles": ["admin"]},
    ],
)
def test_bad_settings_are_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ConnectorContentError, match=next(iter(bad))) as caught:
        parse_settings(credential(**bad))
    assert "placeholder" not in str(caught.value)


def test_settings_do_not_depend_on_order() -> None:
    first = parse_settings(credential(tables=["incident", "kb_knowledge"], ticket_fields=[]))
    second = parse_settings(credential(tables=["kb_knowledge", "incident"]))
    assert first.fingerprint() == second.fingerprint()


@pytest.mark.parametrize("value", ["a^ORactive=true", "javascript:gs.x()", "", "a,b", "a b", "x\n"])
def test_query_injection_is_refused(value: str) -> None:
    with pytest.raises(ConnectorContentError, match="value"):
        equals("sys_id", value)


def test_conditions() -> None:
    with pytest.raises(ConnectorContentError, match="field"):
        equals("a^b", "1")
    with pytest.raises(ConnectorContentError, match="field"):
        one_of("sys_id", [])
    assert Condition("a", ">", ("5",)).accepts({"a": "6"})
    assert not Condition("a", ">", ("5",)).accepts({"b": "6"})
    assert value_of({"a": 5}, "a") is None
    assert (display_of({"a": "x"}, "a"), display_of({}, "a")) == ("x", "")
    assert display_of({"a": {"value": "x", "display_value": None}}, "a") == ""
    with pytest.raises(ConnectorContentError, match="time"):
        parse_time("yesterday")


async def ask(answer: httpx.Response | Exception) -> TablePage:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "acme.service-now.com"
        if isinstance(answer, Exception):
            raise answer
        return answer

    settings = parse_settings(credential())
    async with ServiceNowClient(settings, httpx.MockTransport(handle)) as client:
        return await client.get_rows("incident", [], fields=(), order=("sys_id",), limit=2)


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401), ConnectorAuthError),
        (httpx.Response(403), ConnectorPermissionError),
        (httpx.Response(400), ConnectorContentError),
        (httpx.Response(404), ConnectorContentError),
        (httpx.Response(202), ConnectorProviderUnavailableError),
        (httpx.Response(503), ConnectorProviderUnavailableError),
        (
            httpx.Response(302, headers={"Location": "https://evil.example.com/"}),
            ConnectorProviderUnavailableError,
        ),
        (httpx.ConnectTimeout("slow"), ConnectorProviderUnavailableError),
        (httpx.Response(200, text="<html>asleep</html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[]), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={"result": ["x"]}), ConnectorProviderUnavailableError),
        (
            httpx.Response(200, json={"result": [], "error": {"message": "cancelled"}}),
            ConnectorProviderUnavailableError,
        ),
        (httpx.Response(200, json={"result": []}), ConnectorContentError),
        (
            httpx.Response(
                200, json={"result": [{"sys_id": "a/b"}]}, headers={"X-Total-Count": "1"}
            ),
            ConnectorContentError,
        ),
    ],
)
async def test_error_table(answer: httpx.Response | Exception, error: type[Exception]) -> None:
    with pytest.raises(error) as caught:
        await ask(answer)
    assert "placeholder" not in str(caught.value)


async def test_rate_limit_keeps_the_wait_time() -> None:
    with pytest.raises(ConnectorRateLimitError) as caught:
        await ask(httpx.Response(429, headers={"Retry-After": "90"}))
    assert caught.value.retry_after_seconds == 90


def test_html_to_text() -> None:
    html = (
        "<h1>Reset&nbsp;it</h1><style>p{}</style><script>alert(1)</script>"
        "<p>One\n  two<br>three</p><ul><li>a</li><li></li></ul>"
        "<table><tr><td>x</td><td>y</td></tr></table><b>end</b>"
    )
    assert html_to_text(html) == "Reset it\nOne two\nthree\n- a\nx | y\nend"


def test_article_text_and_dates() -> None:
    row = {"number": "KB1", "short_description": "Wiki", "article_type": "wiki", "wiki": "Hello"}
    assert normalizer.article_text(row) == "KB1: Wiki\n\nHello\n"
    assert normalizer.article_text({}) == "Untitled\n"
    today = date(2026, 12, 20)
    row = {"workflow_state": "published"}
    assert normalizer.is_published(row, today)
    assert normalizer.is_published({**row, "valid_to": "2026-12-20 23:00:00"}, today)
    assert not normalizer.is_published({**row, "valid_to": "2026-12-19"}, today)


def test_ticket_text_never_holds_work_notes_or_people() -> None:
    settings = parse_settings(credential())
    row = {
        "number": "INC1",
        "short_description": "Printer",
        "state": {"value": "6", "display_value": "Resolved"},
        "opened_at": {"value": "2026-12-01 10:00:00", "display_value": "01/12/2026"},
        "description": "Broken",
        "comments": {"value": "", "display_value": "2026-12-01 - Ann (Comments)\nHelp"},
        "work_notes": "secret",
        "caller_id": {"value": sid(1), "display_value": "Ann Example"},
    }
    assert normalizer.ticket_text(row, settings) == (
        "INC1: Printer\n\nState: Resolved\nOpened: 2026-12-01 10:00:00 UTC\n\n"
        "Description:\nBroken\n\nCustomer-visible comments:\n2026-12-01 - Ann (Comments)\nHelp\n"
    )
    assert "work_notes" not in normalizer.ticket_fields(settings)
    quiet = parse_settings(credential(include_comments=False))
    assert "comments" not in normalizer.ticket_fields(quiet)
    assert "Help" not in normalizer.ticket_text(row, quiet)
