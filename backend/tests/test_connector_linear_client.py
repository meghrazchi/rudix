"""Linear: only reading, within the documented limits, and what every bad answer means."""

from __future__ import annotations

import math
import time
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.linear import client as client_module
from app.domains.connectors.providers.linear.access import item_access, people, teams_of
from app.domains.connectors.providers.linear.client import linear_client, page_of
from app.domains.connectors.providers.linear.content import ENTRIES_PER_CALL, ITEMS_PER_CALL
from app.domains.connectors.providers.linear.directory import (
    LIST_PAGE,
    MEMBERS_PER_TEAM,
    TEAMS_PER_CALL,
)
from app.domains.connectors.providers.linear.normalizer import MAX_TEXT_CHARS, Scope, build
from app.domains.connectors.providers.linear.queries import Query
from app.domains.connectors.providers.linear.walker import CHANGES_PER_CALL
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.connector_simulation.providers._linear_graphql import MAX_COMPLEXITY, complexity, parse

CREDENTIAL = {"access_token": "placeholder"}
SCOPE = Scope(uuid4(), uuid4())
MOMENT = "2026-01-01T00:00:00.000Z"

# The largest variables each query is sent with.
_ITEMS = {"filter": {}, "first": ITEMS_PER_CALL, "after": "x", "includeArchived": True}
_CHANGES = {**_ITEMS, "first": CHANGES_PER_CALL}
_MORE = {"id": "x", "first": ENTRIES_PER_CALL, "after": "x"}
LARGEST: dict[Query, dict[str, Any]] = {
    Query.TEAMS: {"filter": {}, "first": LIST_PAGE, "after": "x"},
    Query.TEAM_MEMBERS: {"ids": [], "teams": TEAMS_PER_CALL, "first": MEMBERS_PER_TEAM},
    Query.USERS: {"first": LIST_PAGE, "after": "x"},
    Query.ISSUES: _ITEMS,
    Query.PROJECTS: _ITEMS,
    Query.DOCUMENTS: _ITEMS,
    Query.ISSUE_COMMENTS: _MORE,
    Query.PROJECT_UPDATES: _MORE,
    Query.CHANGED_ISSUES: _CHANGES,
    Query.CHANGED_PROJECTS: _CHANGES,
    Query.CHANGED_DOCUMENTS: _CHANGES,
}


@pytest.mark.parametrize("query", list(Query))
def test_every_query_only_reads_and_stays_under_the_complexity_limit(query: Query) -> None:
    text = query.value
    assert text.startswith(f"query {text.split()[1].split('(')[0]}(")
    assert "mutation" not in text and "subscription" not in text
    # The strict parser takes exactly one operation, and only a query.
    fields = parse(text, LARGEST[query])
    assert len(fields) == 1
    assert math.ceil(complexity(fields)) <= MAX_COMPLEXITY / 1.5


async def _ask(answer: Any) -> dict[str, Any]:
    async with linear_client(CREDENTIAL, httpx.MockTransport(answer)) as client:
        return await client.run(Query.USERS, {"first": 1})


async def test_request_goes_to_one_address_with_the_fixed_text() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": {"users": None}})

    assert await _ask(answer) == {"users": None}
    [request] = seen
    assert (request.method, str(request.url)) == ("POST", "https://api.linear.app/graphql")
    assert request.headers["authorization"] == "Bearer placeholder"
    assert set(Query) >= {Query(httpx.Response(200, content=request.content).json()["query"])}


def _errors(status: int, **extensions: str) -> httpx.Response:
    body = {"data": {"users": {}}, "errors": [{"message": "x", "extensions": extensions}]}
    return httpx.Response(status, json=body)


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401), ConnectorAuthError),
        (_errors(400, code="AUTHENTICATION_ERROR"), ConnectorAuthError),
        (_errors(200, type="authentication error"), ConnectorAuthError),
        (httpx.Response(403), ConnectorPermissionError),
        (_errors(200, type="forbidden"), ConnectorPermissionError),
        (httpx.Response(429), ConnectorRateLimitError),
        (_errors(400, code="RATELIMITED"), ConnectorRateLimitError),
        (httpx.Response(400), ConnectorContentError),
        (_errors(200, code="INVALID_INPUT"), ConnectorContentError),
        (httpx.Response(408), ConnectorProviderUnavailableError),
        (httpx.Response(500), ConnectorProviderUnavailableError),
        (_errors(200), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={"errors": "strange"}), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={"errors": ["strange"]}), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[]), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={"data": None}), ConnectorProviderUnavailableError),
        (httpx.Response(200, html="<html>"), ConnectorProviderUnavailableError),
        (
            httpx.Response(302, headers={"location": "https://evil.example.test"}),
            ConnectorProviderUnavailableError,
        ),
    ],
)
async def test_error_table(answer: httpx.Response, error: type[Exception]) -> None:
    calls = []

    def reply(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        return answer

    with pytest.raises(error) as caught:
        await _ask(reply)
    assert type(caught.value) is error
    assert calls == ["api.linear.app"], "a redirect is not followed"


async def test_network_error_and_oversized_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    with pytest.raises(ConnectorProviderUnavailableError, match="request failed"):
        await _ask(broken)
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 5)
    with pytest.raises(ConnectorContentError, match="too large"):
        await _ask(lambda request: httpx.Response(200, json={"data": {}}))


async def test_missing_token_sends_nothing() -> None:
    with pytest.raises(ConnectorAuthError):
        async with linear_client({"access_token": " "}):
            raise AssertionError("not reached")


@pytest.mark.parametrize(
    ("headers", "low", "high"),
    [
        ({"Retry-After": "17"}, 17, 17),
        ({}, 60, 60),
        ({"X-RateLimit-Complexity-Remaining": "0"}, 60, 60),
        ({"X-RateLimit-Requests-Remaining": "5", "X-RateLimit-Requests-Reset": "+600"}, 60, 60),
        (
            {"X-RateLimit-Complexity-Remaining": "0", "X-RateLimit-Complexity-Reset": "+600"},
            598,
            602,
        ),
        (
            {"X-RateLimit-Requests-Remaining": "0", "X-RateLimit-Requests-Reset": "+99999"},
            3600,
            3600,
        ),
    ],
)
async def test_wait_time_of_a_limit(headers: dict[str, str], low: int, high: int) -> None:
    ready = {
        name: str((int(time.time()) + int(value)) * 1000) if value.startswith("+") else value
        for name, value in headers.items()
    }
    with pytest.raises(ConnectorRateLimitError) as caught:
        await _ask(lambda request: httpx.Response(429, headers=ready))
    assert low <= (caught.value.retry_after_seconds or 0) <= high


def test_a_page_never_ends_silently() -> None:
    def page(**info: Any) -> dict[str, Any]:
        return {"nodes": [{"id": "1"}], "pageInfo": info}

    assert page_of(page(hasNextPage=False)) == ([{"id": "1"}], None)
    assert page_of(page(hasNextPage=True, endCursor="b"), "a")[1] == "b"
    for bad in (
        None,
        {"nodes": []},
        {"nodes": None, "pageInfo": {"hasNextPage": False}},
        {"nodes": [{}], "pageInfo": {"hasNextPage": False}},
        page(),
        page(hasNextPage=True),
        page(hasNextPage=True, endCursor="a"),
    ):
        with pytest.raises(ConnectorProviderUnavailableError):
            page_of(bad, "a")


# -- pure functions ------------------------------------------------------------------------


def test_access_is_unknown_when_no_team_is_named() -> None:
    teams = {"teams": {"nodes": [{"id": "a"}, {}, None]}}
    assert teams_of("project", teams) == {"a"}
    assert teams_of("document", {"project": teams}) == {"a"}
    assert teams_of("document", {"issue": {"team": {"id": "b"}}, "project": teams}) == {"b"}
    assert teams_of("document", {"issue": {}}) == set()
    for kind, node in (
        ("issue", {}),
        ("issue", {"team": {"id": ""}}),
        ("project", {"teams": None}),
        ("document", {"generalAccess": "view"}),
        # Personal, although somebody put it next to a team.
        ("document", {"team": {"id": "a"}, "generalAccess": None}),
    ):
        assert item_access(kind, node) == ItemAccess.unknown()
    assert item_access("document", {"team": {"id": "a"}, "generalAccess": "view"}).readers


def test_people_are_left_out_when_in_doubt() -> None:
    user = {"id": "1", "active": True, "app": False, "guest": False, "email": "A@example.test"}
    assert [p.email for p in people([user], whole_workspace=True)] == ["a@example.test"]
    for name in ("active", "app", "guest"):
        unsure = {key: value for key, value in user.items() if key != name}
        assert people([unsure], whole_workspace=True) == []
    for email in (None, "no address", "a@" + "b" * 400):
        assert people([{**user, "email": email}], whole_workspace=False)[0].email is None


def test_missing_values_have_plain_substitutes() -> None:
    node = {"id": "1", "updatedAt": MOMENT}
    issue = build(SCOPE, "issue", node, [{"id": "c", "body": "hm", "createdAt": MOMENT}])
    assert issue.item.title == "Untitled issue"
    assert issue.item.source_url == "https://linear.app"
    assert issue.item.provider_parent_id is None
    assert "Unknown author (2026-01-01 00:00 UTC):\nhm" in issue.text
    assert build(SCOPE, "project", node).item.provider_parent_id is None
    document = build(SCOPE, "document", {**node, "issue": {"id": "i"}, "content": "x"})
    assert document.item.provider_parent_id == "issue:i"
    assert build(SCOPE, "document", {**node, "updatedAt": "2026-01-01T00:00:00"}).item.updated_at
    with pytest.raises(ConnectorProviderUnavailableError, match="without its time"):
        build(SCOPE, "issue", {"id": "1"})


def test_order_of_comments_and_huge_texts() -> None:
    node = {"id": "1", "updatedAt": MOMENT, "description": "y" * (MAX_TEXT_CHARS + 5)}
    assert build(SCOPE, "issue", node).text.endswith("\n[truncated]\n")
    comments = [{"id": i, "body": i, "createdAt": MOMENT} for i in "ab"]
    node["description"] = ""
    first = build(SCOPE, "issue", node, comments)
    second = build(SCOPE, "issue", node, comments[::-1])
    assert first.item.content_hash == second.item.content_hash
