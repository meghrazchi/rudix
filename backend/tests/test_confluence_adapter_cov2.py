"""Coverage round 2: Confluence adapter comments in delta sync, bad ids, empty bodies."""

from __future__ import annotations

from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.confluence import adapter as confluence
from app.domains.connectors.providers.confluence import normalizer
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
        return httpx.Response(200, json={"results": [_PAGE]})
    if path.endswith("/child/comment"):
        return httpx.Response(200, json={"results": [_COMMENT]})
    if path.endswith("/child/attachment"):
        return httpx.Response(200, json={"results": []})
    return httpx.Response(404)


async def test_delta_sync_with_comments_emits_a_delta_item_per_comment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _install(monkeypatch, confluence, _handler)
    org, conn = uuid4(), uuid4()
    page = await confluence.ConfluenceConnectorAdapter().delta_sync(
        organization_id=str(org),
        connection_id=str(conn),
        external_source_id=None,
        provider_source_id="OPS",
        decrypted_credential=_credential(include_comments=True),
        cursor={"since": "2026-01-01T00:00:00.000Z"},
        page_size=10,
    )
    kinds = [item.item.item_type.value if item.item else None for item in page.items]
    assert len(page.items) == 2 and kinds[0] != kinds[1]
    assert all(item.is_deleted is False for item in page.items)
    assert all(item.item and item.item.organization_id == org for item in page.items)
    assert page.next_cursor == {"since": "2026-02-01T10:00:00.000Z", "start": 0}
    assert page.has_more is False
    assert any(r.url.path.endswith("/child/comment") for r in seen)
    search = next(r for r in seen if r.url.path.endswith("/content/search"))
    assert "space.key in" in search.url.params["cql"]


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


async def test_cached_blank_body_downloads_as_nothing_and_idless_pages_are_not_cached() -> None:
    adapter = confluence.ConfluenceConnectorAdapter()
    adapter._cache_page_body(_credential(), {"title": "no id"})
    assert not adapter._page_body_cache._entries
    adapter._cache_page_body(
        _credential(), {"id": "7", "title": "Blank", "body": {"storage": {"value": "  "}}}
    )
    assert (
        await adapter.download_file_content(
            provider_item_id="7", mime_type=None, decrypted_credential=_credential()
        )
        is None
    )
    assert adapter._page_body_cache.get(_credential(), "7") is None  # consumed by the download
    adapter._cache_page_body(_credential(), _PAGE)
    body = await adapter.download_file_content(
        provider_item_id="100", mime_type=None, decrypted_credential=_credential()
    )
    assert body == (b"Restart the service", "Runbook.txt", "text/plain")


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
