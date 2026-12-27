"""Amazon S3 connector: signature, settings, listing, errors, and downloads. No network."""

from __future__ import annotations

import gzip
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote_plus
from uuid import uuid4

import httpx
import pytest
from botocore.auth import S3SigV4Auth  # type: ignore[import-untyped]
from botocore.awsrequest import AWSRequest  # type: ignore[import-untyped]
from botocore.credentials import Credentials  # type: ignore[import-untyped]

from app.domains.connectors.providers.amazon_s3 import client as client_module
from app.domains.connectors.providers.amazon_s3.adapter import AmazonS3Adapter
from app.domains.connectors.providers.amazon_s3.config import REGIONS, S3Config, parse_config
from app.domains.connectors.providers.amazon_s3.listing import S3Object, parse_xml
from app.domains.connectors.providers.amazon_s3.normalizer import item_id, key_of, normalize
from app.domains.connectors.providers.amazon_s3.registration import REGISTRATION
from app.domains.connectors.providers.amazon_s3.signing import signed_headers
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    DeltaPage,
    ItemPage,
)

KEY_ID = "PLACEHOLDERKEYID"
SECRET = "placeholder/not+a/real+secret"
ORG, CONNECTION = str(uuid4()), str(uuid4())
Handler = Callable[[httpx.Request], httpx.Response]


def credential(account: dict[str, Any] | None = None, **settings: Any) -> dict[str, Any]:
    base = {
        "access_key_id": KEY_ID,
        "secret_access_key": SECRET,
        "region": "eu-west-1",
        "bucket": "documents",
    }
    return {
        "service_account_json": {**base, **(account or {})},
        "connection_scope": f"{ORG}:{CONNECTION}",
        **settings,
    }


def entry(key: str, **fields: Any) -> str:
    values = {
        "LastModified": "2026-03-01T10:00:00.000Z",
        "ETag": '"abc"',
        "Size": 10,
        "StorageClass": "STANDARD",
        **fields,
    }
    inner = "".join(f"<{name}>{value}</{name}>" for name, value in values.items())
    return f"<Contents><Key>{quote_plus(key, safe='/')}</Key>{inner}</Contents>"


def listing(
    *entries: str, token: str | None = None, bucket: str = "documents", prefix: str = ""
) -> httpx.Response:
    more = f"<NextContinuationToken>{token}</NextContinuationToken>" if token else ""
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        f"<Name>{bucket}</Name><Prefix>{quote_plus(prefix, safe='/')}</Prefix>"
        f"<EncodingType>url</EncodingType><IsTruncated>{str(bool(token)).lower()}</IsTruncated>"
        f"{more}{''.join(entries)}</ListBucketResult>"
    )
    return httpx.Response(200, content=body.encode())


def error(status: int, code: str = "", headers: dict[str, str] | None = None) -> httpx.Response:
    body = f"<Error><Code>{code}</Code><Message>private</Message></Error>" if code else ""
    return httpx.Response(status, content=body.encode(), headers=headers)


def adapter(handler: Handler) -> AmazonS3Adapter:
    return AmazonS3Adapter(httpx.MockTransport(handler))


async def full(handler: Handler, given: dict[str, Any] | None = None, **values: Any) -> ItemPage:
    arguments: dict[str, Any] = {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": given or credential(),
        "cursor": {},
        "page_size": 100,
        **values,
    }
    return await adapter(handler).list_items(**arguments)


async def delta(handler: Handler, cursor: dict[str, Any], **settings: Any) -> DeltaPage:
    return await adapter(handler).delta_sync(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=credential(**settings),
        cursor=cursor,
        page_size=100,
    )


async def download(
    handler: Handler, key: str = "a.txt", **settings: Any
) -> tuple[bytes, str, str] | None:
    return await adapter(handler).download_file_content(
        provider_item_id=item_id(key),
        mime_type=None,
        decrypted_credential=credential(**settings),
    )


# -- signature --------------------------------------------------------------------------------


def test_signature_is_the_one_of_the_aws_sdk() -> None:
    moment = datetime(2013, 5, 24, tzinfo=UTC)
    host, path = "examplebucket.s3.amazonaws.com", "/photos/A%20%2B%20%C3%BC.txt"
    query = "list-type=2&prefix=J%2F"
    ours = signed_headers(
        host=host,
        encoded_path=path,
        encoded_query=query,
        region="us-east-1",
        access_key_id=KEY_ID,
        secret_access_key=SECRET,
        now=moment,
    )
    assert ours["x-amz-date"] == "20130524T000000Z"
    assert SECRET not in str(ours)
    request = AWSRequest(
        method="GET",
        url=f"https://{host}{path}?{query}",
        headers={name: value for name, value in ours.items() if name != "Authorization"},
    )
    request.context["timestamp"] = ours["x-amz-date"]
    signer = S3SigV4Auth(Credentials(KEY_ID, SECRET), "s3", "us-east-1")
    text = signer.string_to_sign(request, signer.canonical_request(request))
    signer._inject_signature_to_request(request, signer.signature(text, request))
    assert ours["Authorization"] == request.headers["Authorization"]


async def test_the_address_is_sent_as_signed() -> None:
    """httpx must not encode or rewrite what the signature covers."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"text")

    key = "a b/ü+&=?#%41//x~(1)'!*.txt"
    assert await download(handler, key) == (b"text", "x~(1)'!*.txt", "text/plain")
    assert seen[0].url.raw_path == (b"/a%20b/%C3%BC%2B%26%3D%3F%23%2541//x~%281%29%27%21%2A.txt")
    assert seen[0].url.host == "documents.s3.eu-west-1.amazonaws.com"
    assert SECRET not in str(seen[0].headers)
    assert "/eu-west-1/s3/aws4_request" in seen[0].headers["authorization"]


async def test_bucket_with_a_dot_is_in_the_path() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return listing(bucket="docs.example.com")

    account = {"bucket": "docs.example.com"}
    assert (await full(handler, credential(account))).items == []
    given = credential(account)
    await adapter(lambda r: seen.append(r.url) or httpx.Response(200)).download_file_content(  # type: ignore[func-returns-value]
        provider_item_id=item_id("a.txt"), mime_type=None, decrypted_credential=given
    )
    assert [(url.host, url.path) for url in seen] == [
        ("s3.eu-west-1.amazonaws.com", "/docs.example.com"),
        ("s3.eu-west-1.amazonaws.com", "/docs.example.com/a.txt"),
    ]


# -- settings ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "said"),
    [
        ({}, "not connected"),
        ({"service_account_json": "text"}, "not connected"),
        (credential({"access_key_id": None}), "not complete"),
        (credential({"access_key_id": "short"}), "not complete"),
        (credential({"secret_access_key": "with a space in it"}), "not complete"),
        (credential({"access_key_id": "ASIAPLACEHOLDER0"}), "temporary"),
    ],
)
def test_a_missing_key_asks_to_connect(given: dict[str, Any], said: str) -> None:
    with pytest.raises(ConnectorAuthError, match=said):
        parse_config(given)


@pytest.mark.parametrize(
    "region",
    ["", "eu-west-9", "EU-WEST-1", "eu-west-1.evil.test/", "evil.test#", "cn-north-1", None],
)
def test_only_known_regions(region: Any) -> None:
    with pytest.raises(ConnectorPermissionError, match="region"):
        parse_config(credential({"region": region}))


@pytest.mark.parametrize(
    "bucket",
    [
        *("", "ab", "a" * 64, "Upper", "under_score", "a..b", "-start", "end-", "192.168.5.4"),
        *("evil.test/", "evil.test#", "user@evil", "a:80", "a%2fb", "line\nbreak"),
        *("xn--abc", "point-s3alias", "x--ol-s3", "x.mrap", "x--usw2-az1--x-s3", "t--table-s3"),
    ],
)
def test_only_bucket_names(bucket: str) -> None:
    with pytest.raises(ConnectorPermissionError, match="bucket name"):
        parse_config(credential({"bucket": bucket}))


@pytest.mark.parametrize("region", sorted(REGIONS))
def test_every_host_is_an_aws_endpoint(region: str) -> None:
    assert parse_config(credential({"region": region})).host.endswith(f".s3.{region}.amazonaws.com")


@pytest.mark.parametrize(
    ("settings", "said"),
    [
        ({"prefix": 5}, "folder"),
        ({"prefix": "a/../b"}, "folder"),
        ({"prefix": "x" * 1024}, "folder"),
        ({"prefix": "\ud800"}, "folder"),
        ({"file_types": ["exe"]}, "file types"),
        ({"file_types": "pdf"}, "file types"),
        ({"max_file_size_mb": "many"}, "file size"),
    ],
)
def test_bad_settings_are_said_plainly(settings: dict[str, Any], said: str) -> None:
    with pytest.raises(ConnectorPermissionError, match=said):
        parse_config(credential(**settings))


@pytest.mark.parametrize(
    ("given", "prefix"),
    [(None, ""), ("", ""), (" / ", ""), ("hr", "hr/"), ("/hr/2026/", "hr/2026/")],
)
def test_a_folder_is_a_whole_folder(given: str | None, prefix: str) -> None:
    assert parse_config(credential(prefix=given)).prefix == prefix


def test_settings_and_defaults() -> None:
    config = parse_config(credential({"access_key_id": f" {KEY_ID}\n"}))
    assert (config.access_key_id, config.max_bytes) == (KEY_ID, 25 * 1024 * 1024)
    assert config.file_types == ("docx", "pdf", "txt")
    assert parse_config(credential(max_file_size_mb=5000)).max_bytes == 100 * 1024 * 1024
    assert KEY_ID not in repr(config) and SECRET not in repr(config)
    changed = {
        parse_config(credential(**settings)).fingerprint()
        for settings in ({}, {"prefix": "a"}, {"file_types": ["md"]}, {"max_file_size_mb": 1})
    }
    assert len(changed) == 4


def test_registration_asks_for_no_secret_as_a_setting() -> None:
    assert REGISTRATION.oauth is None and REGISTRATION.reports_access
    assert set(REGISTRATION.config_schema["properties"]) == {
        "prefix",
        "file_types",
        "max_file_size_mb",
    }


# -- items ------------------------------------------------------------------------------------


def config(**settings: Any) -> S3Config:
    return parse_config(credential(**settings))


def item(key: str = "a.txt", *, given: S3Config | None = None, **fields: Any) -> Any:
    values = {
        "size": 10,
        "etag": "abc",
        "last_modified": "2026-03-01T10:00:00.000Z",
        "storage_class": "STANDARD",
        **fields,
    }
    return normalize(
        S3Object(key=key, **values),
        given or config(),
        organization_id=uuid4(),
        connection_id=uuid4(),
    )


def test_item() -> None:
    found = item("hr/Räise plan.PDF")
    assert (found.title, found.mime_type) == ("Räise plan.PDF", "application/pdf")
    assert key_of(found.provider_item_id) == "hr/Räise plan.PDF"
    assert "hr" not in found.provider_item_id
    assert found.updated_at == datetime(2026, 3, 1, 10, tzinfo=UTC)
    assert found.access == ItemAccess.unknown()
    assert found.source_url == (
        "https://eu-west-1.console.aws.amazon.com/s3/object/documents"
        "?region=eu-west-1&prefix=hr%2FR%C3%A4ise%20plan.PDF"
    )


@pytest.mark.parametrize(
    ("key", "fields"),
    [
        ("folder/", {"size": 0}),
        ("photo.png", {}),
        ("noextension", {}),
        ("folder/.pdf", {}),
        ("folder/ .pdf", {}),
        ("empty.txt", {"size": 0}),
        ("huge.txt", {"size": 26 * 1024 * 1024}),
        ("cold.txt", {"storage_class": "GLACIER"}),
        ("cold.txt", {"storage_class": "DEEP_ARCHIVE"}),
        ("a/../b.txt", {}),
        ("./b.txt", {}),
        ("x" * 765 + ".txt", {}),
    ],
)
def test_left_out(key: str, fields: dict[str, Any]) -> None:
    assert item(key, **fields) is None


def test_ids_keep_every_key_apart() -> None:
    keys = [" a.txt", "a.txt", "A.txt", "a\n.txt", "b/a.txt", "x" * 764 + ".txt"]
    found = [item(key) for key in keys]
    assert [key_of(entry.provider_item_id) for entry in found] == keys
    assert found[3].title == "a .txt"
    for broken in ("a", "_w", "not base64!"):
        with pytest.raises(ConnectorContentError):
            key_of(broken)


def test_hash_follows_the_content_only() -> None:
    first = item().content_hash
    assert item(last_modified="2027-01-01T00:00:00Z", storage_class="GLACIER_IR").content_hash == (
        first
    )
    assert item(etag="other").content_hash != first
    without = item(etag="")
    assert without.content_hash != item(etag="", last_modified="2027-01-01").content_hash


def test_times_and_long_addresses() -> None:
    assert item(last_modified="soon").updated_at.year == 1970
    assert item(last_modified="2026-01-01T00:00:00").updated_at.tzinfo is not None
    long = item("ü" * 380 + ".txt")
    assert long.source_url == (
        "https://eu-west-1.console.aws.amazon.com/s3/buckets/documents?region=eu-west-1"
    )
    gov = parse_config(credential({"region": "us-gov-west-1"}))
    assert item(given=gov).source_url.startswith("https://console.amazonaws-us-gov.com/s3/object/")


# -- listing ------------------------------------------------------------------------------------


async def test_full_pass_then_changes() -> None:
    asked: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(dict(request.url.params))
        if "continuation-token" in request.url.params:
            return listing(entry("hr/b.txt"), prefix="hr/")
        return listing(entry("hr/a b+c.txt"), token="next+/=", prefix="hr/")

    given = credential(prefix="hr")
    first = await full(handler, given)
    assert first.has_more and first.next_cursor is not None
    assert key_of(first.items[0].provider_item_id) == "hr/a b+c.txt"
    assert "hr" not in str(first.next_cursor) and KEY_ID not in str(first.next_cursor)
    last = await full(handler, given, cursor=first.next_cursor)
    assert (last.has_more, last.next_cursor, len(last.items)) == (False, None, 1)
    assert asked[0] == {
        "encoding-type": "url",
        "list-type": "2",
        "max-keys": "100",
        "prefix": "hr/",
    }
    assert asked[1]["continuation-token"] == "next+/="

    # The cursor of the full pass starts the changes at the beginning, with the same hashes.
    page = await delta(handler, first.next_cursor, prefix="hr")
    assert page.has_more and not page.full_pass_needed
    assert page.items[0].item is not None
    assert page.items[0].item.content_hash == first.items[0].content_hash
    end = await delta(handler, page.next_cursor or {}, prefix="hr")
    assert (end.has_more, end.full_pass_needed, end.next_cursor) == (False, True, None)
    assert ["continuation-token" in query for query in asked[2:]] == [False, True]


async def test_other_settings_start_the_listing_again() -> None:
    asked: list[bool] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append("continuation-token" in request.url.params)
        return listing(entry("a.txt"), token="next")

    page = await full(handler)
    await full(handler, credential(file_types=["txt"]), cursor=page.next_cursor)
    assert asked == [False, False]


async def test_pages_of_other_files_are_passed_over() -> None:
    limits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        limits.append(request.url.params["max-keys"])
        return listing(entry("photo.png"), token=f"t{len(limits)}")

    page = await full(handler, page_size=5000)
    assert page.items == [] and page.has_more
    assert (page.next_cursor or {})["token"] == "t10"
    assert limits == ["1000"] * 10


async def test_a_repeated_page_is_an_error() -> None:
    with pytest.raises(ConnectorProviderUnavailableError, match="repeated"):
        await full(lambda _: listing(token="same"))


async def test_no_separate_sources() -> None:
    with pytest.raises(ConnectorPermissionError, match="separate sources"):
        await full(lambda _: listing(), provider_source_id="other")


async def test_plain_names_without_encoding() -> None:
    body = (
        "<ListBucketResult><Name>documents</Name><IsTruncated>false</IsTruncated>"
        "<Contents><Key>a+b &amp; %41.txt</Key><Size>3</Size></Contents></ListBucketResult>"
    )
    page = await full(lambda _: httpx.Response(200, content=body.encode()))
    assert page.items[0].title == "a+b & %41.txt"


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"<html><body>busy</body></html>",
        b"<ListBucketResult><Name>documents</Name>",
        b"\xff\xfe",
        b"<ListBucketResult><Name>documents</Name></ListBucketResult>",
        b"<ListBucketResult><Name>documents</Name><IsTruncated>true</IsTruncated>"
        b"</ListBucketResult>",
        b"<ListBucketResult><Name>other</Name><IsTruncated>false</IsTruncated></ListBucketResult>",
        b"<ListBucketResult><Name>documents</Name><Prefix>x/</Prefix>"
        b"<IsTruncated>false</IsTruncated></ListBucketResult>",
        b"<ListBucketResult><Name>documents</Name><IsTruncated>false</IsTruncated>"
        b"<Contents><Size>1</Size></Contents></ListBucketResult>",
        b"<ListBucketResult><Name>documents</Name><IsTruncated>false</IsTruncated>"
        b"<Contents><Key>a.txt</Key></Contents></ListBucketResult>",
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


# -- errors --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "expected", "said"),
    [
        (error(403, "InvalidAccessKeyId"), ConnectorAuthError, "connect again"),
        (error(403, "SignatureDoesNotMatch"), ConnectorAuthError, "connect again"),
        (error(400, "ExpiredToken"), ConnectorAuthError, "connect again"),
        (error(401), ConnectorAuthError, "connect again"),
        (error(403, "AccessDenied"), ConnectorPermissionError, "s3:ListBucket"),
        (error(404, "NoSuchBucket"), ConnectorPermissionError, "does not exist"),
        (error(400, "InvalidRequest"), ConnectorPermissionError, "rejected"),
        (error(400, "AuthorizationHeaderMalformed"), ConnectorPermissionError, "another AWS"),
        (error(403, "RequestTimeTooSkewed"), ConnectorProviderUnavailableError, "clock"),
        (error(400, "RequestTimeout"), ConnectorProviderUnavailableError, "400"),
        (error(307, "TemporaryRedirect"), ConnectorProviderUnavailableError, "307"),
        (error(500, "InternalError"), ConnectorProviderUnavailableError, "500"),
        (error(503), ConnectorProviderUnavailableError, "503"),
        (error(408), ConnectorProviderUnavailableError, "408"),
    ],
)
async def test_errors(answer: httpx.Response, expected: type[Exception], said: str) -> None:
    with pytest.raises(expected, match=said) as caught:
        await full(lambda _: answer)
    assert "private" not in str(caught.value) and "documents" not in str(caught.value)


@pytest.mark.parametrize(
    ("answer", "seconds"),
    [
        (error(503, "SlowDown"), 60),
        (error(503, "SlowDown", {"Retry-After": "7"}), 7),
        (error(429), 60),
    ],
)
async def test_slow_down(answer: httpx.Response, seconds: int) -> None:
    with pytest.raises(ConnectorRateLimitError) as caught:
        await full(lambda _: answer)
    assert caught.value.retry_after_seconds == seconds


@pytest.mark.parametrize(
    ("region", "said"),
    [("us-west-2", "another AWS region: us-west-2$"), ("evil.test", "another AWS region$")],
)
async def test_a_redirect_is_not_followed(region: str, said: str) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        headers = {"location": "https://evil.test/", "x-amz-bucket-region": region}
        return error(301, "PermanentRedirect", headers)

    with pytest.raises(ConnectorPermissionError, match=said):
        await full(handler)
    assert calls == ["documents.s3.eu-west-1.amazonaws.com"]


async def test_unreachable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("private address", request=request)

    with pytest.raises(ConnectorProviderUnavailableError, match=r"^Amazon S3 is unreachable$"):
        await full(handler)


# -- downloads --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (error(404, "NoSuchKey"), ConnectorContentError),
        (error(403, "InvalidObjectState"), ConnectorContentError),
        (error(400, "KMS.DisabledException"), ConnectorContentError),
        (error(403, "AccessDenied"), ConnectorPermissionError),
        (error(404, "NoSuchBucket"), ConnectorPermissionError),
        (error(403, "InvalidAccessKeyId"), ConnectorAuthError),
        (error(503, "SlowDown"), ConnectorRateLimitError),
        (error(503), ConnectorProviderUnavailableError),
    ],
)
async def test_download_errors(answer: httpx.Response, expected: type[Exception]) -> None:
    with pytest.raises(expected):
        await download(lambda _: answer)


async def test_download_stops_at_the_size_limit() -> None:
    body = b"x" * (1024 * 1024 + 1)
    assert await download(lambda _: httpx.Response(200, content=body), max_file_size_mb=1) is None


async def test_download_of_compressed_objects() -> None:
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
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    assert await download(handler, "a.txt", prefix="hr") is None
    assert await download(handler, "a.txt", file_types=["pdf"]) is None
