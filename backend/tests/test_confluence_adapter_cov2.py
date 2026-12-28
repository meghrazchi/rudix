"""Coverage round 2: Confluence adapter comments in delta sync, bad ids, empty bodies."""

from __future__ import annotations

from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.confluence import adapter as confluence
from app.domains.connectors.providers.confluence import normalizer
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)
from tests.test_drive_confluence_adapters_cov import _install

_PAGE = {
    "id": "100",
    "title": "Runbook",
    "body": {"storage": {"value": "<p>Restart the <b>service</b></p>"}},
    "version": {"number": 3, "when": "2026-02-01T10:00:00.000Z"},
    "space": {"key": "OPS"},
    "_links": {"webui": "/spaces/OPS/pages/100"},
}
_COMMENT = {
    "id": "c1",
    "container": {"id": "100", "type": "page"},
    "body": {"storage": {"value": "<p>Looks right</p>"}},
    "version": {"number": 1, "when": "2026-02-02T09:00:00.000Z"},
}


def _credential(**extra: object) -> dict[str, object]:
    return {
        "connection_scope": "org:connection",
        "cloud_id": "cloud-1",
        "access_token": "tok",
        "site_url": "https://acme.test",
        **extra,
    }


def _handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("/content/search"):
        if 'type = "comment"' in request.url.params["cql"]:
            return httpx.Response(200, json={"results": [_COMMENT]})
        return httpx.Response(200, json={"results": [_PAGE]})
    if path.endswith("/child/attachment"):
        return httpx.Response(200, json={"results": []})
    return httpx.Response(404)


async def _delta(credential: dict[str, object], cursor: dict[str, object]) -> object:
    return await confluence.ConfluenceConnectorAdapter().delta_sync(
        organization_id=str(uuid4()),
        connection_id=str(uuid4()),
        external_source_id=None,
        provider_source_id="OPS",
        decrypted_credential=credential,
        cursor=cursor,
        page_size=10,
    )


async def test_delta_sync_lists_comments_after_the_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _install(monkeypatch, confluence, _handler)
    credential = _credential(include_comments=True)
    since = "2026-01-01T00:00:00+00:00"
    first = await _delta(credential, {"since": since})
    assert [item.item.item_type.value for item in first.items] == ["wiki_page"]
    assert first.has_more and first.next_cursor["since"] == since
    second = await _delta(credential, first.next_cursor)
    assert [item.item.item_type.value for item in second.items] == ["comment"]
    assert not second.has_more
    # The next delta starts where this one began, not at its last change.
    assert second.next_cursor["since"] == first.next_cursor["began"]
    assert all("space.key in" in request.url.params["cql"] for request in seen)


async def test_comments_follow_the_filter_of_their_page(monkeypatch: pytest.MonkeyPatch) -> None:
    on_blog = {**_COMMENT, "id": "c2", "container": {"id": "5", "type": "blogpost"}}
    elsewhere = {**_COMMENT, "id": "c3", "container": {"id": "101", "type": "page"}}

    def answer(request: httpx.Request) -> httpx.Response:
        if "id in (100, 101)" in request.url.params["cql"]:
            return httpx.Response(200, json={"results": [_PAGE]})
        return httpx.Response(200, json={"results": [_COMMENT, on_blog, elsewhere]})

    _install(monkeypatch, confluence, answer)
    credential = _credential(include_comments=True, cql_filter='label = "x"')
    page = await _delta(credential, {"since": "2026-01-01T00:00:00+00:00", "list": "comments"})
    assert [item.provider_item_id for item in page.items] == ["comment-c1"]


@pytest.mark.parametrize(
    "cursor",
    [
        {},
        {"start": 50},
        {"since": "2026-01-01T00:00:00+00:00", "start": 0},
        {"since": "2026-01-01T00:00:00+00:00", "scope": "another choice"},
    ],
)
async def test_unusable_position_needs_a_full_pass(cursor: dict[str, object]) -> None:
    assert (await _delta(_credential(), cursor)).full_pass_needed


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(200, content=b"<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[]), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={}), ConnectorProviderUnavailableError),
        (
            httpx.Response(200, json={"results": [], "_links": {"next": "/x?start=2"}}),
            ConnectorProviderUnavailableError,
        ),
        (
            httpx.Response(200, json={"results": [], "_links": {"next": "/x?cursor=same"}}),
            ConnectorProviderUnavailableError,
        ),
        (httpx.Response(410), ConnectorContentError),
        (httpx.ConnectError("no route"), ConnectorProviderUnavailableError),
    ],
)
async def test_unusable_answers(
    monkeypatch: pytest.MonkeyPatch, answer: httpx.Response | Exception, error: type[Exception]
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        return answer

    _install(monkeypatch, confluence, handle)
    with pytest.raises(error):
        await _delta(_credential(), {"since": "2026-01-01T00:00:00+00:00", "cursor": "same"})


async def test_deleted_page_has_nothing_to_download(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, confluence, lambda _: httpx.Response(200, json={"results": []}))
    found = await confluence.ConfluenceConnectorAdapter().download_file_content(
        provider_item_id="100", mime_type=None, decrypted_credential=_credential()
    )
    assert found is None


async def test_attachments_need_valid_org_and_connection_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, confluence, _handler)
    adapter = confluence.ConfluenceConnectorAdapter()
    for extra in (
        {},
        {"_organization_id": str(uuid4())},
        {"_organization_id": "not-a-uuid", "_connection_id": str(uuid4())},
        {"_organization_id": str(uuid4()), "_connection_id": "nope"},
    ):
        assert (
            await adapter.fetch_attachments(
                provider_item_id="100", decrypted_credential=_credential(**extra)
            )
            == []
        )


async def test_blank_bodies_download_as_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    blank = {"id": "7", "title": "Blank", "body": {"storage": {"value": "  "}}}
    answer = {"results": [_PAGE, blank, {"title": "no id"}]}
    seen = _install(monkeypatch, confluence, lambda _: httpx.Response(200, json=answer))
    adapter = confluence.ConfluenceConnectorAdapter()
    page = await adapter.list_items(
        organization_id=str(uuid4()),
        connection_id=str(uuid4()),
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=_credential(),
        cursor={},
        page_size=10,
    )
    assert [item.provider_item_id for item in page.items] == ["100", "7"]
    found = [
        await adapter.download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=_credential()
        )
        for item_id in ("7", "100")
    ]
    assert found == [None, (b"Restart the service", "Runbook.txt", "text/plain")]
    assert len(seen) == 1
    assert adapter._page_body_cache.get(_credential(), "7") is None  # consumed by the download


def test_normalizer_datetime_and_html_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    before = normalizer.datetime.now(normalizer.UTC)
    assert normalizer._parse_datetime(None) >= before
    assert normalizer._parse_datetime("") >= before
    naive = normalizer._parse_datetime("2026-03-04T05:06:07")
    assert naive.tzinfo is normalizer.UTC and (naive.year, naive.hour) == (2026, 5)
    aware = normalizer._parse_datetime("2026-03-04T05:06:07Z")
    assert aware.utcoffset().total_seconds() == 0  # type: ignore[union-attr]
    assert normalizer._parse_datetime("not a date") >= before

    def explode(self: object, data: str) -> None:
        raise RuntimeError("parser broke")

    monkeypatch.setattr(normalizer._HTMLTextExtractor, "feed", explode)
    assert normalizer._storage_html_to_text("<p>raw</p>") == "<p>raw</p>"
    assert normalizer._storage_html_to_text(None) == ""
