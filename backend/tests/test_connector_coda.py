"""Coda: settings, client, permissions, and texts."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.coda import client as client_module
from app.domains.connectors.providers.coda.access import doc_access
from app.domains.connectors.providers.coda.client import CodaRefusedError, coda_client
from app.domains.connectors.providers.coda.config import parse_settings, require_sources
from app.domains.connectors.providers.coda.normalizer import (
    MAX_TEXT_CHARS,
    Column,
    link,
    page_text,
    read_columns,
    row_text,
    timestamp,
)
from app.domains.connectors.providers.coda.plugin import ADAPTER
from app.domains.connectors.providers.coda.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.connector_contract import setup_problems, shared_state

# -- settings and registration -------------------------------------------------------


def test_registration_is_complete() -> None:
    assert setup_problems(REGISTRATION, ADAPTER) == []
    assert shared_state(ADAPTER) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"sources": "doc:abc"},
        {"sources": ["doc:../x"]},
        {"sources": ["folder:abc"]},
        {"sources": ["doc:abc"], "workspace_id": "abc"},
    ],
)
def test_bad_settings_are_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ConnectorPermissionError):
        parse_settings(bad)


def test_settings_need_a_choice() -> None:
    with pytest.raises(ConnectorPermissionError, match="at least one"):
        require_sources(parse_settings({}))
    with pytest.raises(ConnectorPermissionError, match="at most"):
        require_sources(parse_settings({"sources": [f"doc:abc{n}" for n in range(51)]}))
    assert parse_settings({}, source_id="doc:abc").sources == ("doc:abc",)


# -- client --------------------------------------------------------------------------


async def ask(answer: httpx.Response | Exception) -> dict[str, Any]:
    def reply(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer placeholder"
        if isinstance(answer, Exception):
            raise answer
        return answer

    credential = {"api_token": "placeholder", "connection_scope": "one"}
    async with coda_client(credential, ScopedMemory(), httpx.MockTransport(reply)) as client:
        return await client.get("whoami")


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401), ConnectorAuthError),
        (httpx.Response(403), ConnectorPermissionError),
        (httpx.Response(404), CodaRefusedError),
        (httpx.Response(410), CodaRefusedError),
        (httpx.Response(400), CodaRefusedError),
        (httpx.Response(302, headers={"location": "https://evil.test"}), "unavailable"),
        (httpx.Response(408), "unavailable"),
        (httpx.Response(503), "unavailable"),
        (httpx.Response(200, text="<html>"), "unavailable"),
        (httpx.Response(200, json=[]), "unavailable"),
        (httpx.ReadTimeout("simulated"), "unavailable"),
    ],
)
async def test_every_refusal_has_its_error(answer: Any, error: Any) -> None:
    expected = ConnectorProviderUnavailableError if error == "unavailable" else error
    with pytest.raises(expected) as caught:
        await ask(answer)
    assert "placeholder" not in str(caught.value)


@pytest.mark.parametrize(("headers", "wait"), [({}, 6), ({"retry-after": "44"}, 44)])
async def test_limits_say_how_long_to_wait(headers: dict[str, str], wait: int) -> None:
    with pytest.raises(ConnectorRateLimitError) as caught:
        await ask(httpx.Response(429, headers=headers))
    assert caught.value.retry_after_seconds == wait


async def test_an_endless_answer_is_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "MAX_ANSWER_BYTES", 5)
    with pytest.raises(CodaRefusedError, match="too large"):
        await ask(httpx.Response(200, json={"items": []}))


async def test_without_a_token_nothing_is_asked() -> None:
    with pytest.raises(ConnectorAuthError, match="missing"):
        async with coda_client({}, ScopedMemory()):
            raise AssertionError("no client without a token")


async def test_lists_keep_their_distance(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(client_module.asyncio, "sleep", sleep)
    pace: ScopedMemory[float] = ScopedMemory()
    for scope in ("one", "one", "two"):
        credential = {"api_token": "placeholder", "connection_scope": scope}
        async with coda_client(credential, pace) as client:
            await client.wait_for_list()
    assert len(waits) == 1 and 0 < waits[0] <= client_module.SECONDS_BETWEEN_LISTS


@pytest.mark.parametrize(
    "pages",
    [
        [{"items": [], "nextPageToken": "a"}, {"items": [], "nextPageToken": "a"}],
        [
            {"items": [], "nextPageToken": "a"},
            {"items": [], "nextPageToken": "b"},
            {"items": [], "nextPageToken": "a"},
        ],
        [{"items": None}],
        [{"items": ["odd"]}],
    ],
)
async def test_a_list_that_cannot_be_whole_is_an_error(pages: list[dict[str, Any]]) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=pages.pop(0)))
    credential = {"api_token": "placeholder", "connection_scope": "one"}
    async with coda_client(credential, ScopedMemory(), transport) as client:
        with pytest.raises(ConnectorProviderUnavailableError):
            await client.every("docs", {})


# -- permissions ---------------------------------------------------------------------


def grant(access: str = "readonly", **principal: Any) -> dict[str, Any]:
    return {"access": access, "principal": principal}


def readers(permissions: list[dict[str, Any]], owner: object = None) -> set[str]:
    return {reader.provider_id for reader in doc_access(permissions, owner).readers}


def test_who_reads_a_doc() -> None:
    found = readers(
        [
            grant(type="email", email="Olga@Example.test"),
            grant("comment", type="group", groupId="grp-1"),
            grant("write", type="domain", domain="Example.test"),
            grant(type="workspace", workspaceId="ws-1"),
            grant(type="anyone"),
            grant(type="internalAccess", internalAccessType="support"),
            grant(type="email", email="nonsense"),
            grant(type="group", groupId="../x"),
            grant(type="domain", domain="no spaces"),
            grant(type="workspace", workspaceId="x"),
            grant("someday", type="email", email="later@example.test"),
        ],
        "vera@example.test",
    )
    assert found == {
        "olga@example.test",
        "grp-1",
        "domain:example.test",
        "workspace:ws-1",
        "vera@example.test",
    }


def test_a_public_link_alone_opens_nothing() -> None:
    access = doc_access([grant(type="anyone")], None)
    assert access.mode is ItemAccessMode.restricted and not access.readers


def test_a_refusal_never_widens() -> None:
    shared = [
        grant(type="domain", domain="example.test"),
        grant(type="email", email="olga@example.test"),
        grant(type="group", groupId="grp-1"),
        grant(type="email", email="gino@example.test"),
    ]
    person = grant("none", type="email", email="gino@example.test")
    assert readers([*shared, person]) == {"olga@example.test"}
    group = grant("none", type="group", groupId="grp-1")
    # The members of the refused group can also be people of the domain.
    people = {"olga@example.test", "gino@example.test"}
    assert readers([*shared, group]) == people
    unnamed = grant("none", type="group", groupId="../x")
    assert readers([*shared, unnamed]) == people
    assert "domain:example.test" in readers([*shared, grant("none", type="anyone")])


@pytest.mark.parametrize("entry", [{}, {"principal": "x", "access": "write"}, {"principal": {}}])
def test_an_unreadable_entry_closes_the_doc(entry: dict[str, Any]) -> None:
    assert doc_access([entry], "vera@example.test") == ItemAccess.unknown()


# -- texts ---------------------------------------------------------------------------


def test_texts() -> None:
    lines = [
        {"itemContent": {"style": "h1", "content": "Head"}},
        {"itemContent": {"style": "bulletedList", "content": "one", "lineLevel": 1}},
        {"itemContent": None},
    ]
    title, text = page_text("Doc", {"name": " A\nb ", "subtitle": "Sub"}, lines)
    assert title == "A b" and "Doc: Doc\nSubtitle: Sub\n\n# Head\n  - one" in text
    assert page_text("Doc", {}, [])[0] == "Untitled page"
    long = [{"itemContent": {"content": "x" * (MAX_TEXT_CHARS + 5)}}]
    assert page_text("Doc", {}, long)[1].endswith("[truncated]\n")

    columns = read_columns(
        [
            {"id": "a", "name": "Doc", "format": {"type": "text"}},
            {"id": "b", "name": "Flags"},
            {"id": "c", "name": "Go", "format": {"type": "button"}},
        ]
    )
    assert columns == (Column("a", "Doc"), Column("b", "Flags"))
    found = row_text("D", "T", columns, {"values": {"a": True, "b": [False, "", None, 3]}})
    assert found is not None and found[0] == "Row"
    assert "Doc (column): yes" in found[1] and "Flags: no, 3" in found[1]
    assert row_text("D", "T", columns, {"values": {"a": ""}}) is None
    assert row_text("D", "T", columns, {}) is None


@pytest.mark.parametrize(
    "url",
    ["http://coda.io/d", "https://evil.test/d", "https://coda.io@evil.test/", "https://[x", None],
)
def test_a_foreign_link_is_not_stored(url: object) -> None:
    assert link(url, "abc") == "https://coda.io/d/_dabc"
    assert link("https://coda.io/d/x", "abc") == "https://coda.io/d/x"
    assert timestamp("2026-01-01T00:00:00").tzinfo and timestamp(None).year == 1970
