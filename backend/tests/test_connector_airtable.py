"""Airtable: client, settings, access, fields, and texts."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.airtable import client as client_module
from app.domains.connectors.providers.airtable.access import base_access, collaborators, people
from app.domains.connectors.providers.airtable.client import (
    AirtableExpiredError,
    AirtableMissingError,
    AirtableRefusedError,
    airtable_client,
    is_file_url,
)
from app.domains.connectors.providers.airtable.config import parse_settings, require_bases
from app.domains.connectors.providers.airtable.normalizer import (
    MAX_TEXT_CHARS,
    Content,
    comment_entries,
    record_content,
    timestamp,
)
from app.domains.connectors.providers.airtable.plugin import ADAPTER
from app.domains.connectors.providers.airtable.registration import REGISTRATION
from app.domains.connectors.providers.airtable.schema import Base, read_tables
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.connector_contract import setup_problems, shared_state
from tests.connector_simulation.providers.airtable import GROUP, PROJECTS, STAFF, aid
from tests.test_connector_airtable_fake import refusal

CREDENTIAL = {"access_token": "placeholder", "connection_scope": "one"}

# -- client ------------------------------------------------------------------------------


async def ask(answer: httpx.Response | Exception) -> dict[str, Any]:
    def reply(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.airtable.com/v0/meta/bases"
        assert request.headers["authorization"] == "Bearer placeholder"
        if isinstance(answer, Exception):
            raise answer
        return answer

    transport = httpx.MockTransport(reply)
    async with airtable_client(CREDENTIAL, ScopedMemory(), transport) as client:
        return await client.get("meta/bases")


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401, json={}), ConnectorAuthError),
        (refusal("INVALID_PERMISSIONS", 403), ConnectorPermissionError),
        (httpx.Response(404, json={"error": "NOT_FOUND"}), AirtableMissingError),
        (refusal("LIST_RECORDS_ITERATOR_NOT_AVAILABLE", 422), AirtableExpiredError),
        (refusal("INVALID_REQUEST_UNKNOWN", 422), AirtableRefusedError),
        (httpx.Response(413, json=[]), AirtableRefusedError),
        (httpx.Response(400, json={"errors": ["odd"]}), AirtableRefusedError),
        (httpx.Response(302, headers={"location": "https://evil.test"}), "unavailable"),
        (httpx.Response(408), "unavailable"),
        (httpx.Response(503, text="<html>"), "unavailable"),
        (httpx.Response(200, text="<html>"), "unavailable"),
        (httpx.Response(200, json=[]), "unavailable"),
        (httpx.ReadTimeout("simulated"), "unavailable"),
    ],
)
async def test_every_refusal_has_its_error(answer: Any, error: Any) -> None:
    expected = ConnectorProviderUnavailableError if error == "unavailable" else error
    with pytest.raises(expected) as caught:
        await ask(answer)
    assert type(caught.value) is expected
    assert "placeholder" not in str(caught.value) and "simulated" not in str(caught.value)


@pytest.mark.parametrize(
    ("answer", "wait"),
    [
        (refusal("RATE_LIMIT_REACHED", 429), 30),
        (refusal("RATE_LIMIT_REACHED", 429, **{"retry-after": "44"}), 44),
        (refusal("PUBLIC_API_BILLING_LIMIT_EXCEEDED", 429), 3600),
        (httpx.Response(429, text="busy"), 30),
    ],
)
async def test_limits_say_how_long_to_wait(answer: Any, wait: int) -> None:
    with pytest.raises(ConnectorRateLimitError) as caught:
        await ask(answer)
    assert caught.value.retry_after_seconds == wait


async def test_an_endless_answer_is_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "MAX_ANSWER_BYTES", 5)
    with pytest.raises(AirtableRefusedError, match="too large"):
        await ask(httpx.Response(200, json={"bases": []}))


async def test_calls_to_one_base_keep_their_distance(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(client_module.asyncio, "sleep", sleep)
    pace: ScopedMemory[float] = ScopedMemory()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    for scope in ("one", "one", "one", "two"):
        credential = {**CREDENTIAL, "connection_scope": scope}
        async with airtable_client(credential, pace, transport) as client:
            await client.get("x", base_id=PROJECTS)
            await client.get("meta/bases")
    assert len(waits) == 2, "the first call, another connection, and general calls do not wait"
    assert 0 < waits[0] <= 0.22 < waits[1] <= 0.44


async def test_without_a_token_nothing_is_asked() -> None:
    with pytest.raises(ConnectorAuthError, match="missing"):
        async with airtable_client({}, ScopedMemory()):
            raise AssertionError("no client without a token")


@pytest.mark.parametrize(
    ("url", "good"),
    [
        ("https://v5.airtableusercontent.com/v3/u/1", True),
        ("https://v5.airtableusercontent.com:443/x", True),
        ("http://v5.airtableusercontent.com/x", False),
        ("https://v5.airtableusercontent.com:8443/x", False),
        ("https://v5.airtableusercontent.com:port/x", False),
        ("https://user@v5.airtableusercontent.com/x", False),
        ("https://v5.airtableusercontent.com.evil.test/x", False),
        ("https://evilairtableusercontent.com/x", False),
        ("https://169.254.169.254/latest", False),
        ("", False),
    ],
)
def test_file_addresses(url: str, good: bool) -> None:
    assert is_file_url(url) is good


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(410), ConnectorContentError),
        (httpx.Response(302, headers={"location": "http://localhost"}), ConnectorContentError),
        (httpx.Response(503), ConnectorProviderUnavailableError),
        (httpx.Response(429), ConnectorProviderUnavailableError),
        (httpx.ConnectError("simulated"), ConnectorProviderUnavailableError),
    ],
)
async def test_files_that_cannot_be_read(answer: Any, error: type[Exception]) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        if isinstance(answer, Exception):
            raise answer
        return answer

    async with airtable_client(CREDENTIAL, ScopedMemory(), httpx.MockTransport(reply)) as client:
        with pytest.raises(error) as caught:
            await client.download("https://v5.airtableusercontent.com/secret-path", 10)
    assert "secret-path" not in str(caught.value)


# -- settings ----------------------------------------------------------------------------


def test_setup_asks_for_the_bases_only() -> None:
    assert setup_problems(REGISTRATION, ADAPTER) == []
    assert shared_state(ADAPTER) == []
    assert REGISTRATION.oauth is not None
    assert all(scope.endswith(":read") for scope in REGISTRATION.oauth.allowed_scopes)


@pytest.mark.parametrize(
    "settings",
    [
        {"base_ids": "app"},
        {"base_ids": ["../meta"]},
        {"base_ids": [PROJECTS], "file_types": "pdf"},
        {"base_ids": [PROJECTS], "file_types": ["exe"]},
        {"base_ids": [PROJECTS], "max_file_size_mb": 101},
        {"base_ids": [PROJECTS], "max_file_size_mb": "9"},
        {"base_ids": []},
        {"base_ids": [aid("app", n) for n in range(51)]},
    ],
)
def test_bad_settings_are_refused(settings: dict[str, Any]) -> None:
    with pytest.raises(ConnectorPermissionError):
        require_bases(parse_settings(settings))


def test_settings_have_safe_defaults() -> None:
    settings = require_bases(parse_settings({"base_ids": [STAFF, PROJECTS, STAFF]}))
    assert settings.base_ids == (PROJECTS, STAFF)
    assert settings.include_comments and settings.include_files
    assert settings.mime_for("Plan.PDF") == "application/pdf"
    assert [settings.mime_for(name) for name in ("a.exe", ".pdf", "pdf", "a.")] == [None] * 4


# -- access ------------------------------------------------------------------------------


def _lists(entries: list[Any], groups: Any = ()) -> dict[str, Any]:
    empty: list[Any] = []
    return {
        "id": PROJECTS,
        "individualCollaborators": {"baseCollaborators": entries, "workspaceCollaborators": empty},
        "groupCollaborators": {"baseCollaborators": list(groups), "workspaceCollaborators": empty},
    }


def test_only_people_who_read_the_whole_base_count() -> None:
    levels = ("read", "comment", "edit", "create", "owner")
    closed = ("none", "interfaceOnly", "permissionSetOnly", "something new", None)
    entries = [
        {"userId": f"usr{n}", "email": f"{n}@example.test", "permissionLevel": level}
        for n, level in enumerate((*levels, *closed))
    ]
    groups = [
        {"groupId": GROUP, "permissionLevel": "read"},
        {"groupId": "../bases", "permissionLevel": "read"},
        {"groupId": aid("ugp", 2), "permissionLevel": "interfaceOnly"},
    ]
    found = collaborators(_lists([*entries, "odd"], groups))
    assert found is not None
    assert [person.provider_id for person in found[0]] == [f"usr{n}" for n in range(5)]
    assert found[1] == [GROUP]


def test_missing_lists_are_unknown_never_open() -> None:
    whole = _lists([])
    assert base_access(whole).mode is ItemAccessMode.restricted
    for name in ("individualCollaborators", "groupCollaborators"):
        assert base_access({**whole, name: None}) == ItemAccess.unknown()
        assert base_access({**whole, name: {"baseCollaborators": []}}) == ItemAccess.unknown()


def test_people_without_an_id_or_with_an_endless_address() -> None:
    entries = [{"email": "a@example.test"}, "odd", {"userId": "usr1", "email": "a" * 321}]
    assert [(person.provider_id, person.email) for person in people(entries)] == [("usr1", None)]


# -- fields and texts --------------------------------------------------------------------


def _table(*fields: dict[str, Any], **more: Any) -> dict[str, Any]:
    named = [{"id": f"f{n}", "name": f"Field {n}", **field} for n, field in enumerate(fields)]
    return {"id": aid("tbl", 1), "name": "Things", "primaryFieldId": "f0", "fields": named, **more}


def test_fields_that_change_by_themselves_are_left_out() -> None:
    other = _table({"id": "g0", "type": "multipleLookupValues"}, id=aid("tbl", 2), name=None)
    other["fields"][0]["options"] = {"fieldIdInLinkedTable": "f2", "isValid": True}
    table = _table(
        {"type": "singleLineText"},
        {"type": "formula", "options": {"formula": "IF({f0}, 'NOWHERE')", "isValid": True}},
        {"type": "formula", "options": {"formula": "IF({f0} < today(), 1)", "isValid": True}},
        {"type": "formula", "options": {"formula": "{f2} + 1", "referencedFieldIds": ["f2"]}},
        {"type": "formula", "options": {"formula": "{gone}", "isValid": False, "result": None}},
        {"type": "multipleLookupValues", "options": {"result": {"type": "multipleAttachments"}}},
        {"type": "lastModifiedTime"},
        {"type": "button"},
        {"type": "multipleAttachments"},
        {"type": "createdTime", "name": " "},
    )
    first, second = read_tables({"tables": [other, table]})
    assert first.text_fields == (("f0", "Field 0"), ("f1", "Field 1"), ("f9", "f9"))
    assert first.file_fields == ("f8",)
    assert (second.name, second.text_fields) == (aid("tbl", 2), ())
    with pytest.raises(ConnectorProviderUnavailableError, match="id of a table"):
        read_tables({"tables": [_table(id=None)]})


def _content(fields: dict[str, Any]) -> Content | None:
    [table] = read_tables(
        {
            "tables": [
                _table(
                    {"type": "singleLineText", "name": "Name"},
                    {"type": "singleLineText", "name": "Base"},
                    {"type": "number", "name": "Count"},
                )
            ]
        }
    )
    base = Base(PROJECTS, "Projects", ItemAccess.unknown(), (table,))
    return record_content(base, table, {"id": aid("rec", 1), "fields": fields})


def test_a_record_is_readable_text() -> None:
    found = _content({"f0": "First\nline", "f1": "Camp", "f2": 0, "secret": "not asked for"})
    assert found is not None
    assert found.text() == (
        "First line\n\nBase: Projects\nTable: Things\nBase (field): Camp\nCount: 0\n"
        "Name: First\nline\n"
    )
    assert _content({"f0": " ", "f1": None}) is None
    nameless = _content({"f2": 3})
    assert nameless is not None and nameless.title == f"Record {aid('rec', 1)}"


def test_signed_addresses_of_files_are_not_text() -> None:
    texts = []
    for ticket in ("one", "two"):
        address = f"https://v5.airtableusercontent.com/v3/{ticket}"
        found = _content({"f0": f"plan.pdf ({address}), see {address} and https://example.test"})
        assert found is not None
        texts.append(found.text())
    assert texts[0] == texts[1]
    assert "plan.pdf, see  and https://example.test" in texts[0]


def test_very_long_texts_are_cut() -> None:
    found = _content({"f0": "Name", "f1": "x" * MAX_TEXT_CHARS})
    assert found is not None and found.text().endswith("\n[truncated]\n")


def test_comments_name_no_addresses() -> None:
    known, unknown = aid("usr", 1), aid("usr", 2)
    entries = comment_entries(
        [
            {
                "id": "com2",
                "author": {"email": "ann@example.test"},
                "text": f"@[{known}] and @[{unknown}]",
                "mentioned": {known: {"displayName": "Ann", "email": "ann@example.test"}},
                "createdTime": "2026-01-02T00:00:00.000Z",
            },
            {"id": "com1", "text": None, "createdTime": "2026-01-01T00:00:00"},
        ]
    )
    assert [(e.author, e.text) for e in entries] == [
        ("Unknown author", ""),
        ("Unknown author", "@Ann and @somebody"),
    ]


def test_times() -> None:
    assert timestamp("2026-01-02T00:00:00.000Z").isoformat() == "2026-01-02T00:00:00+00:00"
    assert timestamp("2026-01-02T00:00:00").isoformat() == "2026-01-02T00:00:00+00:00"
    assert timestamp(None).year == 1970
