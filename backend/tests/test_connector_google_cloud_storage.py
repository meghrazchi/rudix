"""The Google Cloud Storage connector against handwritten answers."""

from __future__ import annotations

import gzip
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.google_cloud_storage.adapter import (
    GoogleCloudStorageAdapter,
)
from app.domains.connectors.providers.google_cloud_storage.client import StorageClient
from app.domains.connectors.providers.google_cloud_storage.config import (
    is_bucket_name,
    is_project_id,
    parse_config,
)
from app.domains.connectors.providers.google_cloud_storage.normalizer import object_id
from app.domains.connectors.providers.google_cloud_storage.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.google_cloud_storage.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.connector_contract import setup_problems, shared_state

ORG, CONNECTION = str(uuid4()), str(uuid4())
BUCKET = "acme-files"
Handler = Callable[[httpx.Request], httpx.Response]


def credential(**settings: Any) -> dict[str, Any]:
    known = {"access_token": "placeholder", "connection_scope": "org:1", "buckets": [BUCKET]}
    return {**known, **settings}


def entry(name: str, **fields: Any) -> dict[str, Any]:
    known = {"size": "5", "md5Hash": f"md5-{name}", "generation": "1"}
    return {"name": name, **known, "updated": "2026-01-02T03:04:05.678Z", **fields}


def objects(*entries: dict[str, Any], token: str | None = None) -> httpx.Response:
    body: dict[str, Any] = {"kind": "storage#objects"}
    if entries:
        body["items"] = list(entries)
    if token:
        body["nextPageToken"] = token
    return httpx.Response(200, json=body)


def refusal(status: int, reason: str, **headers: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"errors": [{"reason": reason}]}}, headers=headers)


class Google:
    """Answers in order, the last one again and again; keeps the requests."""

    def __init__(self, *answers: httpx.Response | Exception | Handler) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []
        self.adapter = GoogleCloudStorageAdapter(httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.url.host == "storage.googleapis.com"
        assert request.method == "GET"
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, httpx.Response) else answer(request)

    async def call(self, name: str, cursor: dict[str, Any] | None = None, **more: Any) -> Any:
        arguments = {
            "organization_id": ORG,
            "connection_id": CONNECTION,
            "external_source_id": None,
            "provider_source_id": None,
            "decrypted_credential": credential(),
            "cursor": cursor or {},
            "page_size": 2,
            **more,
        }
        return await getattr(self.adapter, name)(**arguments)

    async def full(self, cursor: dict[str, Any] | None = None, **more: Any) -> Any:
        return await self.call("list_items", cursor, **more)

    async def delta(self, cursor: dict[str, Any] | None = None, **more: Any) -> Any:
        return await self.call("delta_sync", cursor, **more)

    async def download(self, name: str = "a.txt", **settings: Any) -> Any:
        """As right after the listing, with the name still in memory."""
        item_id, signed_in = object_id(BUCKET, name), credential(**settings)
        self.adapter._names.put(signed_in, item_id, name)
        return await self.download_id(item_id, signed_in)

    async def download_id(self, item_id: str, signed_in: dict[str, Any] | None = None) -> Any:
        return await self.adapter.download_file_content(
            provider_item_id=item_id,
            mime_type=None,
            decrypted_credential=signed_in or credential(),
        )

    async def sources(self, query: str | None, **more: Any) -> Any:
        return await self.adapter.discover_sources(
            decrypted_credential=more.pop("credential", credential()), query=query, **more
        )


def test_registration() -> None:
    assert REGISTRATION.key == PROVIDER_KEY
    oauth = REGISTRATION.oauth
    assert oauth is not None
    assert oauth.allowed_scopes == {"https://www.googleapis.com/auth/devstorage.read_only"}
    assert setup_problems(REGISTRATION, ADAPTER) == []
    assert shared_state(ADAPTER) == []


async def test_contract() -> None:
    await run_adapter_contract_suite(
        Google(objects(entry("a.txt"))).adapter,
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=credential(),
    )


# -- listing -----------------------------------------------------------------------------------


async def test_an_item() -> None:
    page = await Google(objects(entry("hr/Plan & co #1.PDF"))).full()
    (item,) = page.items
    assert item.provider_item_id == object_id(BUCKET, "hr/Plan & co #1.PDF")
    assert "Plan" not in item.provider_item_id
    assert (item.title, item.mime_type) == ("Plan & co #1.PDF", "application/pdf")
    assert item.source_url == (
        "https://storage.cloud.google.com/acme-files/hr/Plan%20%26%20co%20%231.PDF"
    )
    assert item.updated_at.isoformat() == "2026-01-02T03:04:05.678000+00:00"
    assert item.access is not None and item.access.mode is ItemAccessMode.unknown
    assert item.acl_hash == item.access.digest()
    assert (str(item.organization_id), str(item.connection_id)) == (ORG, CONNECTION)


async def test_full_pass_then_delta_then_full_pass() -> None:
    google = Google(
        objects(entry("a.txt"), token="t1"),
        objects(entry("b.txt")),
        objects(entry("a.txt"), token="t1"),
        objects(entry("b.txt", md5Hash="new")),
    )
    first = await google.full(decrypted_credential=credential(prefix="hr/"))
    assert first.has_more
    last = await google.full(first.next_cursor, decrypted_credential=credential(prefix="hr/"))
    assert (last.has_more, last.next_cursor) == (False, None)
    # The engine starts the delta with the cursor of the last full page.
    delta = await google.delta(first.next_cursor, decrypted_credential=credential(prefix="hr/"))
    assert (delta.has_more, delta.full_pass_needed) == (True, False)
    assert delta.next_cursor != first.next_cursor
    end = await google.delta(delta.next_cursor, decrypted_credential=credential(prefix="hr/"))
    assert (end.has_more, end.full_pass_needed) == (False, True)
    assert delta.items[0].item.content_hash == first.items[0].content_hash
    assert end.items[0].item.content_hash != last.items[0].content_hash
    asked = [request.url.params for request in google.requests]
    assert [params.get("pageToken") for params in asked] == [None, "t1", None, "t1"]
    assert {(params["prefix"], params["maxResults"]) for params in asked} == {("hr/", "2")}


async def test_changed_settings_start_the_list_again() -> None:
    google = Google(objects(entry("a.txt"), token="t1"))
    cursor = (await google.full()).next_cursor
    await google.full(cursor, decrypted_credential=credential(prefix="hr/"))
    assert "pageToken" not in google.requests[-1].url.params
    await google.full(cursor)
    assert google.requests[-1].url.params["pageToken"] == "t1"


async def test_a_schedule_with_its_own_bucket() -> None:
    google = Google(objects())
    page = await google.full(provider_source_id="other-bucket")
    assert page.items == [] and not page.has_more
    assert google.requests[0].url.path == "/storage/v1/b/other-bucket/o"


async def test_long_stretches_without_documents() -> None:
    google = Google(
        objects(entry("a.png"), token="t1"), objects(token="t2"), objects(entry("z.md"))
    )
    page = await google.full()
    assert [item.title for item in page.items] == ["z.md"]
    assert [r.url.params["maxResults"] for r in google.requests] == ["2", "1000", "1000"]
    endless = Google(objects(token="same"))
    page = await endless.full()
    assert (page.items, page.has_more, len(endless.requests)) == ([], True, 10)


@pytest.mark.parametrize(
    "left_out",
    [
        entry("hr/"),
        entry("photo.png"),
        entry(".txt"),
        entry("txt"),
        entry("data.csv"),
        entry("empty.txt", size="0"),
        entry("huge.txt", size=str(25 * 1024 * 1024 + 1)),
        entry("locked.txt", customerEncryption={"encryptionAlgorithm": "AES256"}),
    ],
)
async def test_left_out(left_out: dict[str, Any]) -> None:
    assert (await Google(objects(left_out)).full()).items == []


async def test_long_address_and_missing_fields() -> None:
    long = entry(f"{'é' * 500}.txt")
    bare = {"name": "bare.txt", "generation": "7"}
    page = await Google(objects(long, bare)).full()
    assert page.items[0].source_url == "https://console.cloud.google.com/storage/browser/acme-files"
    assert page.items[1].updated_at.year == 1970
    assert page.items[1].metadata["size"] is None


async def test_what_changes_the_hash() -> None:
    async def digest(**fields: Any) -> str:
        page = await Google(objects({"name": "a.txt", "size": "5", **fields})).full()
        return str(page.items[0].content_hash)

    same = await digest(md5Hash="m", crc32c="c", generation="1", updated="2026-01-01T00:00:00Z")
    assert same == await digest(md5Hash="m", crc32c="c", generation="2", metageneration="9")
    assert same != await digest(md5Hash="n", crc32c="c", generation="1")
    composite = await digest(crc32c="c", generation="1")
    assert composite == await digest(crc32c="c", generation="2")
    assert composite != await digest(crc32c="d", generation="1")
    assert await digest(generation="1") != await digest(generation="2")


# -- errors ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (refusal(401, "authError"), ConnectorAuthError),
        (
            refusal(403, "insufficientPermissions", **{"WWW-Authenticate": "insufficient_scope"}),
            ConnectorAuthError,
        ),
        (refusal(403, "forbidden"), ConnectorPermissionError),
        (refusal(404, "notFound"), ConnectorPermissionError),
        (refusal(400, "userProjectMissing"), ConnectorPermissionError),
        (refusal(400, "invalid"), ConnectorContentError),
        (httpx.Response(400, json=[]), ConnectorContentError),
        (httpx.Response(408), ConnectorProviderUnavailableError),
        (httpx.Response(503, text="down"), ConnectorProviderUnavailableError),
        (
            httpx.Response(302, headers={"Location": "https://evil.example.com/"}),
            ConnectorProviderUnavailableError,
        ),
        (httpx.ReadTimeout("slow"), ConnectorProviderUnavailableError),
        (httpx.Response(200, text="<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[]), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={}), ConnectorProviderUnavailableError),
        (objects({"generation": "1"}), ConnectorProviderUnavailableError),
        (
            httpx.Response(200, json={"kind": "storage#objects", "items": ["x"]}),
            ConnectorProviderUnavailableError,
        ),
        (objects({"name": "no-version.txt"}), ConnectorProviderUnavailableError),
    ],
)
async def test_errors(answer: Any, expected: type[Exception]) -> None:
    google = Google(answer)
    with pytest.raises(expected) as raised:
        await google.full()
    assert type(raised.value) is expected
    assert len(google.requests) == 1
    assert BUCKET not in str(raised.value) and "placeholder" not in str(raised.value)


@pytest.mark.parametrize(
    ("answer", "seconds"),
    [
        (refusal(429, "rateLimitExceeded"), 30),
        (httpx.Response(429, headers={"Retry-After": "7"}), 7),
        (refusal(403, "usageLimits.userRateLimitExceeded"), 30),
    ],
)
async def test_rate_limits(answer: httpx.Response, seconds: int) -> None:
    with pytest.raises(ConnectorRateLimitError) as raised:
        await Google(answer).full()
    assert raised.value.retry_after_seconds == seconds


async def test_not_signed_in() -> None:
    google = Google(objects())
    with pytest.raises(ConnectorAuthError):
        await google.full(decrypted_credential={"buckets": [BUCKET]})
    assert google.requests == []


# -- downloads -----------------------------------------------------------------------------------


async def test_download() -> None:
    google = Google(httpx.Response(200, content=b"hello"))
    assert await google.download("hr/../a?b#c.txt") == (
        b"hello",
        "a?b#c.txt",
        "text/plain",
    )
    assert google.requests[0].url.raw_path == (
        b"/download/storage/v1/b/acme-files/o/hr%2F..%2Fa%3Fb%23c.txt?alt=media"
    )


async def test_download_unpacks_gzip_and_counts_the_unpacked_size() -> None:
    def packed(content: bytes) -> httpx.Response:
        return httpx.Response(200, content=content, headers={"Content-Encoding": "gzip"})

    answer = await Google(packed(gzip.compress(b"hello"))).download()
    assert answer[0] == b"hello"
    bomb = packed(gzip.compress(b"0" * (1024 * 1024 + 1)))
    assert await Google(bomb).download(max_file_size_mb=1) is None
    with pytest.raises(ConnectorContentError):
        await Google(lambda _: _broken_gzip()).download()


def _broken_gzip() -> httpx.Response:
    return httpx.Response(
        200, stream=httpx.ByteStream(b"no gzip"), headers={"Content-Encoding": "gzip"}
    )


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (refusal(403, "forbidden"), ConnectorContentError),
        (refusal(404, "notFound"), ConnectorContentError),
        (refusal(401, "authError"), ConnectorAuthError),
        (refusal(429, "rateLimitExceeded"), ConnectorRateLimitError),
        (httpx.Response(500), ConnectorProviderUnavailableError),
        (
            httpx.Response(302, headers={"Location": "https://evil.example.com/"}),
            ConnectorProviderUnavailableError,
        ),
        (httpx.ConnectError("down"), ConnectorProviderUnavailableError),
    ],
)
async def test_download_errors(answer: Any, expected: type[Exception]) -> None:
    google = Google(answer)
    with pytest.raises(expected):
        await google.download()
    assert len(google.requests) == 1


async def test_ids_that_are_no_files() -> None:
    google = Google(objects())
    assert await google.download("photo.png") is None
    with pytest.raises(ConnectorContentError):
        await google.download_id("acme-files")
    with pytest.raises(ConnectorPermissionError):
        await google.download_id("evil.example.com:443/abc")
    assert google.requests == []


async def test_a_name_is_found_again_after_a_restart() -> None:
    google = Google(
        objects(entry("a.txt"), entry("b.png"), token="t1"),
        objects(entry("c.txt"), token="t2"),
        httpx.Response(200, content=b"hello"),
    )
    assert (await google.download_id(object_id(BUCKET, "c.txt")))[1] == "c.txt"
    # Seen on the way, so it needs no listing.
    assert (await google.download_id(object_id(BUCKET, "a.txt")))[1] == "a.txt"
    assert [r.url.params.get("pageToken") for r in google.requests] == [None, "t1", None, None]
    assert [r.url.path.startswith("/download/") for r in google.requests] == [0, 0, 1, 1]


async def test_names_are_not_shared_between_connections() -> None:
    google = Google(objects())
    google.adapter._names.put(credential(), object_id(BUCKET, "a.txt"), "a.txt")
    with pytest.raises(ConnectorContentError):
        await google.download_id(object_id(BUCKET, "a.txt"), credential(connection_scope="org:2"))
    assert not google.requests[0].url.path.startswith("/download/")


async def test_a_search_for_a_name_does_not_loop() -> None:
    google = Google(objects(entry("a.txt"), token="same"))
    with pytest.raises(ConnectorProviderUnavailableError):
        await google.download_id(object_id(BUCKET, "gone.txt"))
    assert len(google.requests) == 2


async def test_the_client_refuses_a_bad_bucket_itself() -> None:
    async with StorageClient("placeholder") as client:
        with pytest.raises(ConnectorPermissionError):
            await client.list_objects("a/../b")


# -- choosing a bucket -----------------------------------------------------------------------------


async def test_without_a_search_the_choice_and_a_hint_are_shown() -> None:
    google = Google(objects())
    page = await google.sources(None)
    hint, chosen = page.sources
    assert hint.metadata == {"selectable": False}
    assert chosen.provider_source_id == BUCKET
    assert len((await google.sources(" ", credential={"access_token": "placeholder"})).sources) == 1
    assert google.requests == []


async def test_search_for_a_bucket() -> None:
    google = Google(objects())
    page = await google.sources(" gs://Acme-Files/hr/ ")
    assert [source.provider_source_id for source in page.sources] == [BUCKET]
    assert page.next_cursor is None
    assert google.requests[0].url.params["maxResults"] == "1"


async def test_search_for_a_project() -> None:
    def buckets(*names: str, token: str | None = None) -> httpx.Response:
        body = {"kind": "storage#buckets", "items": [{"name": name} for name in names]}
        return httpx.Response(200, json=body | ({"nextPageToken": token} if token else {}))

    google = Google(refusal(404, "notFound"), buckets("one", "Bad/Name", token="t"), buckets("two"))
    first = await google.sources("acme-project", page_size=2)
    assert [source.name for source in first.sources] == ["one"]
    second = await google.sources("acme-project", cursor=first.next_cursor)
    assert ([source.name for source in second.sources], second.next_cursor) == (["two"], None)
    asked = [request.url.params for request in google.requests[1:]]
    assert [(p["project"], p.get("pageToken")) for p in asked] == [
        ("acme-project", None),
        ("acme-project", "t"),
    ]


async def test_search_without_a_result() -> None:
    assert (await Google(objects()).sources("no name!")).sources == []
    nothing = Google(refusal(403, "forbidden"), refusal(400, "invalid"))
    assert (await nothing.sources("acme-project")).sources == []
    with pytest.raises(ConnectorContentError):
        await Google(refusal(400, "invalid")).sources("acme-project", cursor="old")
    with pytest.raises(ConnectorAuthError):
        await Google(refusal(401, "authError")).sources("acme-files")


# -- settings ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["abc", "a_b-c", "files.example.com", "1.2.3", f"{'a' * 63}.{'b' * 63}"]
)
def test_bucket_names(name: str) -> None:
    assert is_bucket_name(name)


@pytest.mark.parametrize(
    "name",
    [
        *("", "ab", "a" * 64, "Upper", "-abc", "abc-", "a..b", ".abc", "192.168.5.4", "goog-x"),
        *("a/b", "a%2fb", "a?b", "a#b", "a@evil.example.com", "abc\n", "a:443", "bücket", "a b"),
        ".".join(["abc"] * 60),
    ],
)
def test_bad_bucket_names(name: str) -> None:
    assert not is_bucket_name(name)


def test_project_ids() -> None:
    for good in ("acme-project", "example.com:acme-project", "123456789012"):
        assert is_project_id(good)
    for bad in ("short", "1project", "project-", "a" * 31, "acme project", ""):
        assert not is_project_id(bad)


@pytest.mark.parametrize(
    "settings",
    [
        {"buckets": []},
        {"buckets": ["one", "two"]},
        {"buckets": "acme-files"},
        {"buckets": ["evil.example.com/"]},
        {"file_types": "pdf"},
        {"file_types": ["exe"]},
        {"max_file_size_mb": "big"},
        {"prefix": 5},
        {"prefix": "a\nb"},
        {"prefix": "/"},
        {"prefix": "gs://acme-files/hr"},
        {"prefix": "é" * 513},
    ],
)
async def test_bad_settings(settings: dict[str, Any]) -> None:
    google = Google(objects())
    with pytest.raises(ConnectorPermissionError):
        await google.full(decrypted_credential=credential(**settings))
    assert google.requests == []


def test_settings_and_defaults() -> None:
    config = parse_config(credential())
    assert (config.prefix, config.file_types) == ("", ("docx", "md", "pdf", "txt"))
    assert config.max_bytes == 25 * 1024 * 1024
    assert parse_config(credential(max_file_size_mb=5000)).max_bytes == 100 * 1024 * 1024
    assert parse_config(credential(file_types=["CSV"])).file_types == ("csv",)
    assert config.fingerprint() != parse_config(credential(prefix="hr/")).fingerprint()
