"""Azure Blob Storage connector: listing, items, errors, and downloads. No network."""

from __future__ import annotations

import gzip
import re
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.azure_blob_storage import client as client_module
from app.domains.connectors.providers.azure_blob_storage.config import parse_config
from app.domains.connectors.providers.azure_blob_storage.listing import Blob, parse_xml
from app.domains.connectors.providers.azure_blob_storage.normalizer import item_id, normalize
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_azure_blob_storage_fake import (
    ACCOUNT_SAS,
    CONNECTION,
    HOST,
    ORG,
    SIGNATURE,
    adapter,
    containers,
    credential,
    delta,
    discover,
    download,
    entry,
    error,
    full,
    listing,
    no_request,
    sas_url,
)

# -- items ------------------------------------------------------------------------------------


def item(name: str = "a.txt", **fields: Any) -> Any:
    values = {
        "size": 10,
        "etag": "0x8DC1",
        "last_modified": "Sun, 01 Mar 2026 10:00:00 GMT",
        **fields,
    }
    return normalize(
        Blob(name=name, **values),
        "docs",
        parse_config(credential()),
        organization_id=uuid4(),
        connection_id=uuid4(),
    )


def test_item() -> None:
    found = item("hr/Räise #1.PDF")
    assert (found.title, found.mime_type) == ("Räise #1.PDF", "application/pdf")
    assert found.provider_item_id == item_id("docs", "hr/Räise #1.PDF")
    assert "hr" not in found.provider_item_id.removeprefix("docs/")
    assert found.updated_at == datetime(2026, 3, 1, 10, tzinfo=UTC)
    assert found.access == ItemAccess.unknown()
    assert found.metadata["path"] == "hr/Räise #1.PDF"
    assert found.source_url == f"https://{HOST}/docs/hr/R%C3%A4ise%20%231.PDF"


@pytest.mark.parametrize(
    ("name", "fields"),
    [
        ("folder/", {"size": 0}),
        ("photo.png", {}),
        ("noextension", {}),
        ("folder/.pdf", {}),
        ("folder/ .pdf", {}),
        ("empty.txt", {"size": 0}),
        ("huge.txt", {"size": 26 * 1024 * 1024}),
        ("a.txt", {"readable": False}),
        ("a/../b.txt", {}),
        ("./b.txt", {}),
    ],
)
def test_left_out(name: str, fields: dict[str, Any]) -> None:
    assert item(name, **fields) is None


def test_names_and_times() -> None:
    assert item("b/a\n.txt").title == "a .txt"
    assert item(size=None).metadata["size"] is None
    assert item(last_modified="soon").updated_at.year == 1970
    assert item(last_modified="Sun, 01 Mar 2026 10:00:00 -0000").updated_at.tzinfo is not None
    assert item("ü" * 1000 + ".txt").source_url == f"https://{HOST}/docs"


def test_hash_follows_the_etag() -> None:
    first = item().content_hash
    assert item(last_modified="Mon, 02 Mar 2026 10:00:00 GMT").content_hash == first
    assert item(etag="0x8DC2").content_hash != first
    assert item(etag="").content_hash != item(etag="", last_modified="").content_hash


# -- listing ------------------------------------------------------------------------------------


async def test_full_pass_over_two_containers_then_changes() -> None:
    asked: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        if request.url.path == "/team":
            return listing(entry("h r/c.txt"), container="team", prefix="h r/")
        if "marker" in request.url.params:
            return listing(entry("h r/b.txt"), prefix="h r/")
        return listing(entry("h r/a & b.txt"), marker="2!next+/=", prefix="h r/")

    given = credential(prefix="h r", containers=["docs", "team"])
    pages = [await full(handler, given)]
    while (cursor := pages[-1].next_cursor) is not None:
        assert pages[-1].has_more and "h r" not in str(cursor) and "sig" not in str(cursor)
        pages.append(await full(handler, given, cursor=cursor))
    assert [[found.title for found in page.items] for page in pages] == [
        ["a & b.txt"],
        ["b.txt"],
        ["c.txt"],
    ]
    assert not pages[-1].has_more
    first = asked[0]
    assert (first.method, first.url.host, first.url.path) == ("GET", HOST, "/docs")
    assert b"prefix=h%20r%2F" in first.url.query
    params = dict(first.url.params)
    assert {name: params[name] for name in ("restype", "comp", "maxresults", "sp", "sig")} == {
        "restype": "container",
        "comp": "list",
        "maxresults": "100",
        "sp": "rl",
        "sig": SIGNATURE,
    }
    assert "include" not in params
    assert first.headers["x-ms-version"] == params["api-version"]
    assert asked[1].url.params["marker"] == "2!next+/="

    # The cursor of the full pass starts the changes at the beginning, with the same hashes.
    page = await delta(handler, pages[1].next_cursor or {}, given)
    assert page.items[0].item is not None and not page.full_pass_needed
    assert page.items[0].item.content_hash == pages[0].items[0].content_hash
    while page.next_cursor is not None:
        page = await delta(handler, page.next_cursor, given)
    assert page.full_pass_needed and not page.has_more
    assert not any(change.is_deleted for change in page.items)


async def test_one_container_of_a_schedule() -> None:
    page = await full(lambda _: listing(container="team"), provider_source_id="team")
    assert (page.items, page.has_more) == ([], False)


async def test_other_settings_start_the_listing_again() -> None:
    asked: list[bool] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append("marker" in request.url.params)
        return listing(entry("a.txt"), marker="next")

    page = await full(handler)
    await full(handler, credential(file_types=["txt"]), cursor=page.next_cursor)
    assert asked == [False, False]


async def test_pages_of_other_files_are_passed_over() -> None:
    limits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        limits.append(request.url.params["maxresults"])
        return listing(entry("photo.png"), marker=f"m{len(limits)}")

    page = await full(handler, page_size=5000)
    assert page.items == [] and page.has_more
    assert (page.next_cursor or {})["marker"] == "m10"
    assert limits == ["1000"] * 10


async def test_empty_containers_are_passed_over() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        name = request.url.path.strip("/")
        return listing(*([entry("a.txt")] if name == "zzz" else []), container=name)

    page = await full(handler, credential(containers=["docs", "team", "zzz"]))
    assert [found.provider_item_id for found in page.items] == [item_id("zzz", "a.txt")]
    assert not page.has_more


async def test_a_repeated_page_is_an_error() -> None:
    with pytest.raises(ConnectorProviderUnavailableError, match="repeated"):
        await full(lambda _: listing(marker="same"))


async def test_only_current_readable_files() -> None:
    page = await full(
        lambda _: listing(
            entry("folder.txt", ResourceType="directory"),
            entry("cold.txt", AccessTier="Archive", ArchiveStatus="rehydrate-pending-to-hot"),
            entry("locked.txt", CustomerProvidedKeySha256="abc"),
            entry("snapshot.txt", outside="<Snapshot>2026-01-01T00:00:00Z</Snapshot>"),
            entry("deleted.txt", outside="<Deleted>true</Deleted>"),
            entry("old.txt", outside="<IsCurrentVersion>false</IsCurrentVersion>"),
            entry("now.txt", outside="<VersionId>1</VersionId><IsCurrentVersion>true"
                  "</IsCurrentVersion>", ResourceType="file", AccessTier="Cold"),
            entry("strange.txt", Content_Length="many"),
            '<Blob><Name Encoded="true">a%EF%BF%BE%20b.txt</Name></Blob>',
        )
    )  # fmt: skip
    assert [found.title for found in page.items] == ["now.txt", "strange.txt", "a\ufffe b.txt"]


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"<html><body>busy</body></html>",
        b"\xff\xfe",
        b'<EnumerationResults ContainerName="docs"><Blobs>',
        b'<EnumerationResults ContainerName="docs"><Blobs/></EnumerationResults>',
        b'<EnumerationResults ContainerName="docs"><NextMarker/></EnumerationResults>',
        b'<EnumerationResults ContainerName="team"><Blobs/><NextMarker/></EnumerationResults>',
        b'<EnumerationResults ContainerName="docs"><Prefix>x/</Prefix><Blobs/><NextMarker/>'
        b"</EnumerationResults>",
        b'<EnumerationResults ContainerName="docs"><Blobs><Blob/></Blobs><NextMarker/>'
        b"</EnumerationResults>",
        b'<EnumerationResults ContainerName="docs"><Blobs><Blob><Name/></Blob></Blobs>'
        b"<NextMarker/></EnumerationResults>",
    ],
)
async def test_an_incomplete_list_never_ends_the_pass(body: bytes) -> None:
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(lambda _: httpx.Response(200, content=body))


def test_entities_are_refused() -> None:
    assert parse_xml(b'<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>') is None


async def test_a_list_has_a_size_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "_MAX_LIST_BYTES", 10)
    with pytest.raises(ConnectorProviderUnavailableError, match="too large"):
        await full(lambda _: listing())


async def test_contract() -> None:
    await run_adapter_contract_suite(
        adapter(lambda _: listing(entry("a.txt"))),
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=credential(),
    )


# -- what can be chosen ---------------------------------------------------------------------------


async def test_containers_of_an_account() -> None:
    asked: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url)
        return containers("$web", "team", "team-b", marker="next")

    page = await discover(handler, query=" Team", cursor="here", page_size=5)
    assert [source.name for source in page.sources] == ["team", "team-b"]
    assert page.sources[0].url == f"https://{HOST}/team"
    assert page.next_cursor == "next"
    assert asked[0].path == "/" and "restype" not in asked[0].params
    assert [asked[0].params[name] for name in ("comp", "prefix", "marker", "maxresults")] == [
        "list",
        "team",
        "here",
        "5",
    ]


async def test_the_container_of_a_container_sas() -> None:
    page = await discover(lambda _: listing(), sas_url("docs"))
    assert [source.provider_source_id for source in page.sources] == ["docs"]
    assert (await discover(lambda _: listing(), sas_url("docs"), query="team")).sources == []
    # The first check of a new SAS asks Azure.
    with pytest.raises(ConnectorAuthError):
        await discover(lambda _: error(403, "AuthenticationFailed"), sas_url("docs"))


# -- errors --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "expected", "said"),
    [
        (error(403, "AuthenticationFailed"), ConnectorAuthError, "new SAS URL"),
        (error(403, headers={"x-ms-error-code": "AuthenticationFailed"}), ConnectorAuthError, "n"),
        (error(400, "InvalidAuthenticationInfo"), ConnectorAuthError, "new SAS URL"),
        (error(401), ConnectorAuthError, "new SAS URL"),
        (error(403, "KeyBasedAuthenticationNotPermitted"), ConnectorAuthError, "user delegation"),
        (error(403, "AuthorizationFailure"), ConnectorPermissionError, "network rules"),
        (error(403, "AuthorizationPermissionMismatch"), ConnectorPermissionError, "permissions"),
        (error(404, "ContainerNotFound"), ConnectorPermissionError, "does not exist"),
        (error(409, "ContainerBeingDeleted"), ConnectorPermissionError, "does not exist"),
        (error(400, "OutOfRangeInput"), ConnectorPermissionError, "rejected"),
        (error(500, "OperationTimedOut"), ConnectorProviderUnavailableError, "500"),
        (error(503), ConnectorProviderUnavailableError, "503"),
        (error(408), ConnectorProviderUnavailableError, "408"),
    ],
)
async def test_errors(answer: httpx.Response, expected: type[Exception], said: str) -> None:
    with pytest.raises(expected, match=said) as caught:
        await full(lambda _: answer)
    assert not re.search("private|docs|exampleaccount|placeholder", str(caught.value))


@pytest.mark.parametrize(
    ("answer", "seconds"),
    [
        (error(503, "ServerBusy"), 30),
        (error(503, "ServerBusy", {"Retry-After": "7"}), 7),
        (error(429), 30),
    ],
)
async def test_server_busy(answer: httpx.Response, seconds: int) -> None:
    with pytest.raises(ConnectorRateLimitError) as caught:
        await full(lambda _: answer)
    assert caught.value.retry_after_seconds == seconds


async def test_a_redirect_is_not_followed() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://evil.test/"})

    with pytest.raises(ConnectorProviderUnavailableError, match="302"):
        await full(handler)
    assert calls == [HOST]


async def test_unreachable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("private address", request=request)

    with pytest.raises(ConnectorProviderUnavailableError, match=r"^Azure Blob Storage is unr"):
        await full(handler)


# -- downloads --------------------------------------------------------------------------------------


async def test_download_asks_for_exactly_this_file() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, content=b"text")

    path = "a b/ü+&=?#%41//x~(1)'!*.txt"
    assert await download(handler, path) == (b"text", "x~(1)'!*.txt", "text/plain")
    address, _, query = seen[0].raw_path.partition(b"?")
    assert address == b"/docs/a%20b/%C3%BC%2B%26%3D%3F%23%2541//x~%281%29%27%21%2A.txt"
    assert seen[0].host == HOST
    assert set(dict(seen[0].params)) == {"api-version", "sig", *ACCOUNT_SAS}
    assert b"sig=placeholder%2Fnot%2Ba%2Freal%2Bsignature%3D" in query


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (error(404, "BlobNotFound"), ConnectorContentError),
        (error(409, "BlobArchived"), ConnectorContentError),
        (error(409, "BlobBeingRehydrated"), ConnectorContentError),
        (error(403, "AuthorizationPermissionMismatch"), ConnectorContentError),
        (error(404, "ContainerNotFound"), ConnectorPermissionError),
        (error(403, "AuthenticationFailed"), ConnectorAuthError),
        (error(503, "ServerBusy"), ConnectorRateLimitError),
        (error(500, "InternalError"), ConnectorProviderUnavailableError),
    ],
)
async def test_download_errors(answer: httpx.Response, expected: type[Exception]) -> None:
    with pytest.raises(expected):
        await download(lambda _: answer)


async def test_download_stops_at_the_size_limit() -> None:
    body = b"x" * (1024 * 1024 + 1)
    assert await download(lambda _: httpx.Response(200, content=body), max_file_size_mb=1) is None


async def test_download_of_compressed_files() -> None:
    packed = {"content-encoding": "gzip"}
    good = httpx.Response(200, content=gzip.compress(b"text"), headers=packed)
    assert await download(lambda _: good) == (b"text", "a.txt", "text/plain")

    def bad(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers=packed, stream=httpx.ByteStream(b"no gzip"))

    with pytest.raises(ConnectorContentError, match="unpacked"):
        await download(bad)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(bad)


async def test_nothing_outside_the_settings_is_downloaded() -> None:
    assert await download(no_request, prefix="hr") is None
    assert await download(no_request, file_types=["pdf"]) is None
    assert await download(no_request, url=sas_url("team"), containers=["team"]) is None


@pytest.mark.parametrize(
    ("provider_item_id", "metadata"),
    [
        (item_id("docs", "a.txt"), None),
        (item_id("docs", "a.txt"), {"path": "b.txt"}),
        ("no-digest", {"path": "a.txt"}),
        ("../x", {"path": "a.txt"}),
    ],
)
async def test_an_id_without_its_path(
    provider_item_id: str, metadata: dict[str, Any] | None
) -> None:
    with pytest.raises(ConnectorContentError):
        await adapter(no_request).download_file_content(
            provider_item_id=provider_item_id,
            mime_type=None,
            decrypted_credential=credential(),
            metadata=metadata,
        )
