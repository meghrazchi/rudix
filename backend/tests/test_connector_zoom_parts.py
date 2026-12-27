"""Settings, HTTP errors, hosts, access, links, and the text of a transcript."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest

from app.domains.connectors.providers.zoom.access import host_access
from app.domains.connectors.providers.zoom.client import ZoomClient, encode_uuid
from app.domains.connectors.providers.zoom.config import parse_config
from app.domains.connectors.providers.zoom.normalizer import (
    RECORDINGS_PAGE,
    normalize,
    transcript_files,
)
from app.domains.connectors.providers.zoom.transcript import vtt_to_text
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_zoom_fake import CONNECTION, ME, ORG, meeting, text_file


@pytest.mark.parametrize("months", [0, 61, True, "12", 1.5])
def test_bad_history_is_refused(months: Any) -> None:
    with pytest.raises(ConnectorPermissionError, match="history"):
        parse_config({"history_months": months})


def test_history_has_a_default() -> None:
    assert parse_config({}).history_months == 12


def client(answer: Any) -> ZoomClient:
    def handle(request: httpx.Request) -> httpx.Response:
        result = answer(request) if callable(answer) else answer
        if isinstance(result, Exception):
            raise result
        assert isinstance(result, httpx.Response)
        return result

    return ZoomClient("placeholder-token", httpx.MockTransport(handle))


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401, json={"code": 124}), ConnectorAuthError),
        (httpx.Response(401, text="no json"), ConnectorAuthError),
        (httpx.Response(400, json={"code": 4700}), ConnectorAuthError),
        (httpx.Response(400, json={"code": 4711}), ConnectorPermissionError),
        (httpx.Response(401, json={"code": 4711}), ConnectorPermissionError),
        (httpx.Response(403, json=["odd"]), ConnectorPermissionError),
        (httpx.Response(404, json={"code": "odd"}), ConnectorPermissionError),
        (httpx.Response(302), ConnectorProviderUnavailableError),
        (httpx.Response(408), ConnectorProviderUnavailableError),
        (httpx.Response(502), ConnectorProviderUnavailableError),
        (httpx.Response(200, text="<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[]), ConnectorProviderUnavailableError),
        (httpx.ReadTimeout("slow"), ConnectorProviderUnavailableError),
    ],
)
async def test_api_errors(answer: Any, error: type[Exception]) -> None:
    async with client(answer) as zoom:
        with pytest.raises(error) as caught:
            await zoom.me()
    assert "placeholder-token" not in str(caught.value)
    if isinstance(answer, httpx.Response) and '"code":4711' in answer.text.replace(" ", ""):
        assert "scope" in str(caught.value)


@pytest.mark.parametrize(
    ("header", "low", "high"),
    [
        ("17", 17, 17),
        ("", 60, 60),
        ("T-odd", 60, 60),
        ("%Y-%m-%dT%H:%M:%SZ", 3400, 3600),
        ("%Y-%m-%dT%H:%M:%S", 3400, 3600),
        ("2020-05-31T00:00:00Z", 1, 1),
    ],
)
async def test_waits_as_long_as_zoom_asks(header: str, low: int, high: int) -> None:
    # A form of time stands for "in an hour", counted now and not when the tests were loaded.
    header = (datetime.now(UTC) + timedelta(hours=1)).strftime(header) if "%" in header else header
    async with client(httpx.Response(429, headers={"Retry-After": header})) as zoom:
        with pytest.raises(ConnectorRateLimitError) as caught:
            await zoom.me()
    assert caught.value.retry_after_seconds is not None
    assert low <= caught.value.retry_after_seconds <= high


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401), ConnectorContentError),
        (httpx.Response(404), ConnectorContentError),
        (httpx.Response(429), ConnectorRateLimitError),
        (httpx.Response(503), ConnectorProviderUnavailableError),
        (httpx.ConnectError("down"), ConnectorProviderUnavailableError),
        (httpx.Response(302), ConnectorContentError),
        (httpx.Response(302, headers={"location": "/again"}), ConnectorContentError),
    ],
)
async def test_file_errors(answer: Any, error: type[Exception]) -> None:
    async with client(answer) as zoom:
        with pytest.raises(error):
            await zoom.download("https://zoom.us/rec/download/x", 10)


_FOREIGN = (
    "https://evil.example.test/x",
    "https://zoom.us.evil.example.test/x",
    "https://evilzoom.us/x",
    "http://zoom.us/x",
    "https://zoom.us:8443/x",
    "https://name@zoom.us/x",
    "https://[broken/x",
    "",
)


@pytest.mark.parametrize("address", _FOREIGN)
async def test_the_token_never_leaves_zoom(address: str) -> None:
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        assert request.headers["authorization"] == "Bearer placeholder-token"
        return httpx.Response(302, headers={"location": address})

    async with client(answer) as zoom:
        with pytest.raises(ConnectorContentError):
            await zoom.download(address, 10)
        assert asked == []
        with pytest.raises(ConnectorContentError):
            await zoom.download("https://acme.zoom.us/x", 10)
    assert asked == ["acme.zoom.us"]


async def test_an_address_that_is_none() -> None:
    async with client(httpx.Response(500)) as zoom:
        with pytest.raises(ConnectorContentError, match="no usable address"):
            await zoom.download("https://zoom.us/\x00", 10)


def test_meeting_ids_are_encoded_as_zoom_wants() -> None:
    assert encode_uuid("a+b/c==") == "a%2Bb%2Fc%3D%3D"
    assert encode_uuid("/ab==") == "%252Fab%253D%253D"
    assert encode_uuid("a//b") == "a%252F%252Fb"


# -- access --------------------------------------------------------------------------------------


def test_only_the_host_reads_a_recording() -> None:
    expected = ItemAccess.restricted([AccessPrincipal.user("host-1", "olga@example.test")])
    assert host_access(ME, meeting("a")) == expected
    # A link that works for everybody is not a list of readers.
    assert host_access(ME, meeting("a", share_recording="publicly")) == expected


@pytest.mark.parametrize("verified", [0, None])
def test_an_unverified_address_matches_nobody(verified: Any) -> None:
    access = host_access({**ME, "verified": verified}, meeting("a"))
    assert access == ItemAccess.restricted([AccessPrincipal.user("host-1")])


@pytest.mark.parametrize(
    ("me", "host"),
    [
        (ME, "host-2"),
        (ME, None),
        ({**ME, "status": "inactive"}, "host-1"),
        ({**ME, "status": None}, "host-1"),
        ({**ME, "id": None}, None),
    ],
)
def test_unclear_access_is_closed(me: dict[str, Any], host: str | None) -> None:
    assert host_access(me, meeting("a", host_id=host)) == ItemAccess.unknown()


# -- items ---------------------------------------------------------------------------------------


def item(source: dict[str, Any]) -> Any:
    return normalize(
        source,
        transcript_files(source),
        organization_id=UUID(ORG),
        connection_id=UUID(CONNECTION),
        access=ItemAccess.unknown(),
    )


def test_only_finished_transcripts_count() -> None:
    files = [
        text_file("video", file_type="MP4"),
        text_file("chat", file_type="CHAT"),
        text_file("summary", file_type="SUMMARY"),
        text_file("busy", status="processing"),
        "odd",
        text_file("good"),
    ]
    assert [f["id"] for f in transcript_files(meeting("a", recording_files=files))] == ["good"]
    assert transcript_files(meeting("a", recording_files=None)) == []
    assert transcript_files(meeting("a", type="96")) == [], "private notes"


def test_hash_follows_the_document_only() -> None:
    first = item(meeting("a"))
    same = item(meeting("a", share_url="https://zoom.us/rec/share/new", host_id="x", duration=1))
    assert same.content_hash == first.content_hash
    new_address = text_file(download_url="https://zoom.us/rec/download/other")
    assert item(meeting("a", recording_files=[new_address])).content_hash == first.content_hash
    for change in (
        {"topic": "New"},
        {"start_time": "2026-01-03T00:00:00Z"},
        {"recording_files": [text_file(file_size=61)]},
    ):
        assert item(meeting("a", **change)).content_hash != first.content_hash


def test_odd_fields() -> None:
    bare = item(meeting("a", topic=" ", start_time=None, duration=None))
    assert (bare.title, bare.updated_at.year) == ("Zoom meeting", 1970)
    assert bare.metadata == {"transcript_parts": 1}
    assert item(meeting("a", start_time="2026-01-02T03:04:05")).updated_at.tzinfo is not None


@pytest.mark.parametrize(
    ("link", "shown"),
    [
        ("https://acme.zoom.us/rec/share/a?pwd=placeholder", "https://acme.zoom.us/rec/share/a"),
        ("https://zoom.us/rec/share/a", "https://zoom.us/rec/share/a"),
        ("https://evil.example.test/a", RECORDINGS_PAGE),
        ("https://name@acme.zoom.us/a", RECORDINGS_PAGE),
        ("http://zoom.us/a", RECORDINGS_PAGE),
        ("https://[broken/a", RECORDINGS_PAGE),
        ("https://zoom.us/" + "a" * 2048, RECORDINGS_PAGE),
        (None, RECORDINGS_PAGE),
    ],
)
def test_links_stay_at_zoom_and_hold_no_passcode(link: str | None, shown: str) -> None:
    assert item(meeting("a", share_url=link)).source_url == shown


# -- text ----------------------------------------------------------------------------------------


def test_cues_become_speaker_turns() -> None:
    text = (
        "\ufeffWEBVTT\r\n\r\nNOTE made by Zoom\r\n\r\n"
        "1\r\n00:00:01.000 --> 00:00:02.000\r\nOlga P.: Hello &amp;\r\nwelcome\r\n\r\n"
        "2\r\n00:00:03.000 --> 00:00:04.000\r\nOlga P.: to <b>all</b> <00:00:03.500>of you\r\n\r\n"
        "3\r\n00:01:05.000 --> 00:01:06.000\r\nwho is there\r\n\r\n"
        "4\r\n00:01:07.000 --> 00:01:08.000\r\nmaybe nobody\r\n\r\n"
        "5\r\n01:02:03.000 --> 01:02:04.000\r\n<v سارا>سلام</v>\r\n\r\n"
        "6\r\n01:02:05.000 --> 01:02:06.000\r\n\r\n"
        "7\r\n02:03.000 --> 02:04.000\r\nVera: at 10:30 we go"
    )
    assert vtt_to_text(text) == (
        "[00:00:01] Olga P.: Hello & welcome to all of you\n\n"
        "[00:01:05] who is there maybe nobody\n\n"
        "[01:02:03] سارا: سلام\n\n"
        "[00:02:03] Vera: at 10:30 we go"
    )


def test_a_long_monologue_gets_new_times() -> None:
    cues = [f"00:00:{n:02d}.000 --> 00:00:59.000\nOlga: {'word ' * 60}" for n in range(8)]
    turns = vtt_to_text("WEBVTT\n\n" + "\n\n".join(cues)).split("\n\n")
    assert [turn[:16] for turn in turns] == ["[00:00:00] Olga:", "[00:00:04] Olga:"]
