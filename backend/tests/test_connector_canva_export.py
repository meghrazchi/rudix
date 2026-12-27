"""Canva connector: export jobs and downloads."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.canva import export
from app.domains.connectors.providers.canva.client import is_download_url
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_canva_fake import PDF, FakeCanva, credential

_FORMATS = "/rest/v1/designs/d1/export-formats"
_START = "/rest/v1/exports"


@pytest.fixture(autouse=True)
def no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(export, "POLL_WAITS", (0, 0))


async def read(fake: FakeCanva, item: str = "d1", **settings: Any) -> Any:
    return await fake.adapter().download_file_content(
        provider_item_id=item,
        mime_type="application/pdf",
        decrypted_credential=credential(**settings),
    )


async def test_a_pdf_is_exported_and_the_token_stays_at_the_api() -> None:
    fake = FakeCanva()
    fake.jobs = [{"status": "in_progress"}, {"status": "success"}]
    assert await read(fake) == (PDF, "d1.pdf", "application/pdf")
    for request in fake.requests:
        sent = "authorization" in request.headers
        assert sent == (request.url.host == "api.canva.com")


async def test_a_sheet_becomes_csv() -> None:
    fake = FakeCanva()
    fake.formats = {"csv": {}}
    fake.files = [b"a,1", b"b,2"]
    assert await read(fake) == (b"a,1\nb,2", "d1.csv", "text/csv")


async def test_designs_without_a_file_are_left_out() -> None:
    fake = FakeCanva()
    assert await read(fake, "../x") is None
    fake.formats = {"mp4": {}}
    assert await read(fake) is None
    fake = FakeCanva()
    for code in ("license_required", "approval_required"):
        fake.jobs = [{"status": "failed", "error": {"code": code}}]
        assert await read(fake) is None
    for status in (403, 404):
        fake.override[_FORMATS] = httpx.Response(status, json={"code": "permission_denied"})
        assert await read(fake) is None
    fake = FakeCanva()
    fake.files = [b"%PDF-" + b"x" * (1024 * 1024)]
    assert await read(fake, max_file_size_mb=1) is None


@pytest.mark.parametrize(
    ("jobs", "error"),
    [
        (
            [{"status": "failed", "error": {"code": "internal_failure"}}],
            ConnectorProviderUnavailableError,
        ),
        ([{"status": "failed"}], ConnectorContentError),
        ([{"status": "success", "urls": []}], ConnectorProviderUnavailableError),
        ([{"status": "odd"}], ConnectorProviderUnavailableError),
        ([{"status": "in_progress", "id": "../x"}], ConnectorProviderUnavailableError),
        ([{"status": "in_progress"}], ConnectorProviderUnavailableError),
    ],
)
async def test_jobs_that_go_wrong(jobs: list[dict[str, Any]], error: type[Exception]) -> None:
    fake = FakeCanva()
    fake.jobs = jobs
    with pytest.raises(error):
        await read(fake)


async def test_answers_without_formats_or_job() -> None:
    fake = FakeCanva()
    fake.override[_START] = httpx.Response(200, json={})
    with pytest.raises(ConnectorProviderUnavailableError):
        await read(fake)
    fake.override[_FORMATS] = httpx.Response(200, json={})
    with pytest.raises(ConnectorProviderUnavailableError):
        await read(fake)


async def test_limits_and_lost_scope_are_not_skipped() -> None:
    fake = FakeCanva()
    fake.override[_START] = httpx.Response(429, json={"code": "too_many_requests"})
    with pytest.raises(ConnectorRateLimitError) as caught:
        await read(fake)
    assert caught.value.retry_after_seconds == 300
    fake.override[_START] = httpx.Response(403, json={"code": "missing_scope"})
    with pytest.raises(ConnectorPermissionError):
        await read(fake)


async def test_the_limit_of_a_day_waits_longer_than_a_short_one() -> None:
    """24 pauses of an hour reach the next day, 24 that start at five minutes do not."""
    fake = FakeCanva()
    answer = {
        "code": "too_many_requests",
        "message": "Too many daily export requests for user",
    }
    fake.override[_START] = httpx.Response(429, json=answer)
    with pytest.raises(ConnectorRateLimitError) as caught:
        await read(fake)
    assert caught.value.retry_after_seconds == 3600
    fake.override[_START] = httpx.Response(429, json=["odd"])
    with pytest.raises(ConnectorRateLimitError) as caught:
        await read(fake)
    assert caught.value.retry_after_seconds == 300


@pytest.mark.parametrize(
    "url",
    [
        "http://export-download.canva.com/a",
        "https://export-download.canva.com.evil.example/a",
        "https://user@export-download.canva.com/a",
        "https://export-download.canva.com:8443/a",
        "https://export-download.canva.com:x/a",
        "https://[",
        5,
    ],
)
async def test_other_download_addresses_are_refused(url: object) -> None:
    assert not is_download_url(url)
    fake = FakeCanva()
    fake.jobs = [{"status": "success", "urls": [url]}]
    with pytest.raises(ConnectorContentError, match="unexpected address"):
        await read(fake)
    assert all(request.url.host == "api.canva.com" for request in fake.requests)


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(302, headers={"location": "https://evil.example/"}),
        httpx.Response(403),
        httpx.Response(200, content=b"<html>expired</html>"),
    ],
)
async def test_downloads_that_fail(answer: httpx.Response) -> None:
    fake = FakeCanva()
    fake.override["/f/0"] = answer
    with pytest.raises(ConnectorProviderUnavailableError):
        await read(fake)


async def test_a_pdf_in_two_files_is_refused() -> None:
    fake = FakeCanva()
    fake.files = [PDF, PDF]
    with pytest.raises(ConnectorContentError, match="more files"):
        await read(fake)


async def test_a_lost_connection_while_downloading() -> None:
    fake = FakeCanva()
    handle = fake.handle

    def broken(request: httpx.Request) -> httpx.Response:
        if request.url.host != "api.canva.com":
            raise httpx.ReadTimeout("slow", request=request)
        return handle(request)

    fake.handle = broken  # type: ignore[method-assign]
    with pytest.raises(ConnectorProviderUnavailableError):
        await read(fake)
