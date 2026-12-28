"""Settings, errors, paging links, and limits of the Front connector."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.front.config import parse_settings
from app.domains.connectors.providers.front.normalizer import html_to_text, moment
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_front_support import (
    FakeFront,
    arguments,
    article,
    credential,
    full,
)


async def _list(front: FakeFront, **settings: Any) -> None:
    await full(front.adapter(), credential(**settings))


def test_settings_by_default() -> None:
    settings = parse_settings({})
    assert (settings.knowledge_base, settings.inboxes) == (True, ())
    assert not settings.comments and not settings.internal_for_teammates
    assert not settings.external_for_everyone
    assert settings.history_months == 12


@pytest.mark.parametrize(
    "given",
    [
        {"sources": []},
        {"sources": "knowledge_base"},
        {"sources": ["inb_1/../me"]},
        {"sources": [3]},
        {"sources": [f"inb_{n}" for n in range(101)]},
        {"history_months": 0},
        {"history_months": True},
        {"include_comments": "yes"},
        {"internal_articles_for_all_teammates": 1},
        {"external_articles_for_everyone": "true"},
    ],
)
def test_bad_settings(given: dict) -> None:
    with pytest.raises(ConnectorPermissionError):
        parse_settings(given)


async def test_no_token() -> None:
    with pytest.raises(ConnectorAuthError):
        await full(FakeFront().adapter(), {})


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ((401, {}), ConnectorAuthError),
        ((403, {}), ConnectorPermissionError),
        ((429, {"retry-after": "7"}), ConnectorRateLimitError),
        ((500, {}), ConnectorProviderUnavailableError),
        ((302, {"location": "https://evil.example.test/"}), ConnectorProviderUnavailableError),
        (httpx.ReadTimeout("slow"), ConnectorProviderUnavailableError),
        (httpx.Response(200, content=b"<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[]), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={"_results": "no"}), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={"_results": [{"id": "x"}]}), ConnectorProviderUnavailableError),
        (httpx.Response(200, content=b" " * (10 * 1024 * 1024 + 1)), ConnectorContentError),
    ],
)
async def test_errors(answer: Any, error: type[Exception]) -> None:
    front = FakeFront()
    front.override["/knowledge_bases"] = answer
    with pytest.raises(error) as caught:
        await _list(front)
    assert "placeholder-token" not in str(caught.value)
    if isinstance(caught.value, ConnectorRateLimitError):
        assert caught.value.retry_after_seconds == 7


async def test_a_refused_article_ends_the_run() -> None:
    front = FakeFront()
    front.override["/knowledge_base_articles/kba_1/content"] = (403, {})
    with pytest.raises(ConnectorPermissionError):
        await _list(front)


@pytest.mark.parametrize(
    "link",
    [
        "https://evil.example.test/knowledge_bases?page_token=2",
        "https://api.frontapp.com.evil.test/knowledge_bases?page_token=2",
        "http://api2.frontapp.com/knowledge_bases?page_token=2",
        "https://api2.frontapp.com:8443/knowledge_bases?page_token=2",
        "https://api2.frontapp.com/teammates?page_token=2",
        "https://api2.frontapp.com/knowledge_bases",
    ],
)
async def test_a_hostile_next_link_is_refused(link: str) -> None:
    front = FakeFront()
    front.override["/knowledge_bases"] = {"_results": [], "_pagination": {"next": link}}
    with pytest.raises(ConnectorProviderUnavailableError):
        await _list(front)


async def test_a_link_on_the_api_host_is_followed_by_its_token_only() -> None:
    front = FakeFront()
    front.page_size = 1
    front.articles["kba_3"] = article("kba_3")
    items, _ = await full(front.adapter(), credential())
    assert len(items) == 3
    assert {request.url.host for request in front.requests} == {"api2.frontapp.com"}


async def test_a_repeating_token_and_an_endless_list_end() -> None:
    front = FakeFront()
    link = "https://api2.frontapp.com/knowledge_bases?page_token=2"
    front.override["/knowledge_bases"] = {"_results": [], "_pagination": {"next": link}}
    with pytest.raises(ConnectorProviderUnavailableError):
        await _list(front)

    counter = iter(range(10_000))

    def endless(request: httpx.Request) -> httpx.Response:
        following = f"https://api2.frontapp.com/inboxes?page_token={next(counter)}"
        return httpx.Response(200, json={"_results": [], "_pagination": {"next": following}})

    front.handle = endless  # type: ignore[method-assign]
    with pytest.raises(ConnectorProviderUnavailableError, match="too many"):
        await front.adapter().discover_sources(decrypted_credential=credential())


async def test_a_base_without_a_status_is_not_guessed() -> None:
    front = FakeFront()
    del front.bases["knb_1"]["status"]
    with pytest.raises(ConnectorProviderUnavailableError):
        await _list(front)


async def test_an_article_that_names_no_base_is_refused() -> None:
    front = FakeFront()
    del front.articles["kba_1"]["_links"]
    with pytest.raises(ConnectorProviderUnavailableError):
        await front.adapter().download_file_content(
            provider_item_id="article:kba_1",
            mime_type=None,
            decrypted_credential=credential(),
        )


async def test_an_unknown_company_is_refused() -> None:
    front = FakeFront()
    front.override["/me"] = {"id": None}
    with pytest.raises(ConnectorProviderUnavailableError):
        await front.adapter().list_items(**arguments(credential(), {}))


async def test_more_items_than_supported_end_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.domains.connectors.providers.front.walk.MAX_ITEMS", 1)
    with pytest.raises(ConnectorProviderUnavailableError):
        await _list(FakeFront())


async def test_an_article_that_vanished_while_listing_is_skipped() -> None:
    front = FakeFront()
    front.override["/knowledge_base_articles/kba_1/content"] = (404, {})
    items, _ = await full(front.adapter(), credential())
    assert set(items) == {"article:kba_2"}


def test_html_and_times() -> None:
    html = "<div><b>bold</b><style>x{}</style><table><tr><th>a</th><td>b</td></tr></table></div>"
    assert html_to_text(html) == "bold\n\na b"
    assert moment(1e30) is None
    assert moment(True) is None
    assert moment("1") is None
