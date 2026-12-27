"""Aha! connector: the HTTP errors, limits, and hostile answers."""

from __future__ import annotations

import time

import httpx
import pytest

from app.domains.connectors.providers.aha import client as client_module
from app.domains.connectors.providers.aha import records, walker
from app.domains.connectors.providers.aha.normalizer import rich_text, timestamp, title_of
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_aha_support import FakeAha, credential, full, record


def answer(**kwargs: object) -> httpx.Response:
    return httpx.Response(200, **kwargs)  # type: ignore[arg-type]


async def discover(fake: FakeAha) -> None:
    await fake.adapter().discover_sources(decrypted_credential=credential())


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(401), ConnectorAuthError),
        (
            httpx.Response(302, headers={"location": "https://evil.example.test"}),
            ConnectorProviderUnavailableError,
        ),
        (httpx.Response(503), ConnectorProviderUnavailableError),
        (answer(content=b"<html>"), ConnectorProviderUnavailableError),
        (answer(json=[1]), ConnectorProviderUnavailableError),
        (answer(json={"products": 1}), ConnectorProviderUnavailableError),
        (
            answer(json={"products": [1], "pagination": {"total_pages": 1}}),
            ConnectorProviderUnavailableError,
        ),
        (answer(json={"products": []}), ConnectorProviderUnavailableError),
        (
            answer(json={"products": [], "pagination": {"total_pages": 2, "current_page": 9}}),
            ConnectorProviderUnavailableError,
        ),
    ],
)
async def test_bad_answers(response: httpx.Response, error: type[Exception]) -> None:
    fake = FakeAha()
    fake.fail["/products"] = response
    with pytest.raises(error):
        await discover(fake)
    assert len(fake.calls) == 1


async def test_an_outage_and_a_missing_token() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no", request=request)

    fake = FakeAha()
    fake.handle = refuse  # type: ignore[method-assign]
    with pytest.raises(ConnectorProviderUnavailableError):
        await discover(fake)
    with pytest.raises(ConnectorAuthError):
        await fake.adapter().discover_sources(decrypted_credential={"subdomain": "acme"})


@pytest.mark.parametrize(
    ("reset", "wait"), [("1800", 1800), ("999999", 3600), (None, 60), ("soon", 60)]
)
async def test_long_limits_go_to_the_engine(reset: str | None, wait: int) -> None:
    fake = FakeAha()
    value = reset if reset in (None, "soon") else str(time.time() + int(str(reset)) - 0.5)
    headers = {} if value is None else {"X-Ratelimit-Reset": value}
    fake.fail["/products"] = httpx.Response(429, headers=headers)
    with pytest.raises(ConnectorRateLimitError) as caught:
        await discover(fake)
    assert caught.value.retry_after_seconds == wait


async def test_short_limits_are_slept_out_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(client_module.asyncio, "sleep", sleep)
    fake = FakeAha()
    fake.fail["/products"] = httpx.Response(429, headers={"X-Ratelimit-Reset": "0"})
    with pytest.raises(ConnectorRateLimitError):
        await discover(fake)
    assert slept == [1, 1] and len(fake.calls) == 3


async def test_a_large_list_is_asked_in_smaller_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeAha()
    fake.records = {f"feature:{n}": record(n) for n in range(10, 30)}
    real = fake.handle

    def large(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/features") and int(request.url.params["per_page"]) > 2:
            return answer(content=b" " * 3000)
        return real(request)

    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 2000)
    fake.handle = large  # type: ignore[method-assign]
    items, _ = await full(fake.adapter(), page_size=10)
    assert len(items) == 20


async def test_a_list_too_large_at_any_size_is_passed_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 1000)
    fake = FakeAha()
    fake.fail["/products/1/epics"] = answer(content=b" " * 3000)
    items, _ = await full(fake.adapter())
    assert len(items) == 2


async def test_large_comments_are_asked_in_smaller_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 2000)
    fake = FakeAha()
    fake.records["feature:11"]["comments_count"] = 1
    fake.fail["/features/11/comments"] = answer(content=b" " * 3000)
    items, _ = await full(fake.adapter())
    assert "feature:11" in items


async def test_comments_and_requirements_are_bounded() -> None:
    fake = FakeAha()
    fake.records["feature:11"].update(
        comments_count=1000,
        requirements=[{"id": str(n), "comments_count": 1} for n in range(200, 212)],
    )
    fake.comments["11"] = [{"id": str(n), "body": "c"} for n in range(200)]
    adapter = fake.adapter()
    items, _ = await full(adapter)
    paths = [call.url.path for call in fake.calls]
    assert paths.count("/api/v1/features/11/comments") == records.MAX_COMMENT_PAGES
    assert sum("/requirements/" in path for path in paths) == 10
    content = await adapter.download_file_content(
        provider_item_id="feature:11",
        mime_type=None,
        decrypted_credential=credential(),
        metadata=items["feature:11"].metadata,
    )
    assert content is not None and "could not be read" in content[0].decode()


async def test_another_record_in_the_answer_is_not_used() -> None:
    fake = FakeAha()
    fake.fail["/features/11"] = answer(json={"feature": record(99)})
    fake.fail["/features/12"] = answer(json={"other": 1})
    items, _ = await full(fake.adapter())
    assert items == {}
    with pytest.raises(ConnectorContentError):
        await fake.adapter().download_file_content(
            provider_item_id="feature:12", mime_type=None, decrypted_credential=credential()
        )


@pytest.mark.parametrize(
    "rows",
    [
        {"features": [{"name": "x"}], "pagination": {"total_pages": 1}},
        {"features": [{"id": 1}], "pagination": {"total_pages": 10_000}},
    ],
)
async def test_lists_that_cannot_be_trusted(rows: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(walker, "MAX_LIST_PAGES", 1)
    fake = FakeAha()
    fake.fail["/products/1/features"] = answer(json=rows)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(fake.adapter())


async def test_a_page_that_repeats_ends_the_run() -> None:
    fake = FakeAha()
    fake.fail["/products/1/features"] = answer(
        json={"features": [{"id": 11}], "pagination": {"total_pages": 5}}
    )
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(fake.adapter())


async def test_too_many_records_end_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(walker, "MAX_RECORDS", 1)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(FakeAha().adapter())


def test_text_of_strange_values() -> None:
    assert rich_text(None) == "" and rich_text({"body": 1}) == ""
    assert rich_text("<p>a</p>\n\n\n<p>  b   c </p>") == "a\n\nb c"
    started = time.monotonic()
    rich_text(" " * 400_000 + "<p>" * 1000 + "\n" * 90_000 + "x")
    for hostile in ("<a ", "a<b ", "<!--", '<a x="', "<", "</"):
        rich_text(hostile * 200_000)
    assert rich_text("x &amp; y<!-- hidden <p> --><br/>z<style>p{}</style><!-- open") == "x & y\nz"
    assert rich_text("1 < 2") == "1 < 2"
    assert time.monotonic() - started < 5
    assert timestamp("nonsense").year == 1970 and timestamp("2026-01-02T03:04:05").tzinfo
    assert title_of("idea", {"id": 5}) == "Idea 5"
    assert title_of("idea", {"name": "a\ud800b"}) == "a?b"


async def test_very_long_text_is_cut_and_a_foreign_address_replaced() -> None:
    fake = FakeAha()
    fake.records = {
        "idea:1": record(
            1,
            description={"body": "word " * 90_000},
            url="https://evil.example.test/x",
            comments_count=None,
        )
    }
    fake.comments["1"] = [{"id": str(n), "body": "long " * 90_000} for n in range(3)]
    adapter = fake.adapter()
    cred = credential(include_ideas=True)
    items, _ = await full(adapter, cred)
    assert items["idea:1"].source_url == "https://acme.aha.io/ideas/ideas/1"
    content = await adapter.download_file_content(
        provider_item_id="idea:1",
        mime_type=None,
        decrypted_credential=cred,
        metadata=items["idea:1"].metadata,
    )
    assert content is not None and content[0].endswith(b"[truncated]\n")
