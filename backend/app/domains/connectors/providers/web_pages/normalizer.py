"""Pure functions: a page that was read to ``NormalizedExternalItem`` and its text."""

from __future__ import annotations

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from uuid import UUID

from app.domains.connectors.providers.web_pages.access import page_access
from app.domains.connectors.providers.web_pages.addresses import last_part
from app.domains.connectors.providers.web_pages.page import HtmlPage
from app.domains.connectors.providers.web_pages.sitemap import moment
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER_KEY = "web_pages"
_NO_TIME = datetime(1970, 1, 1, tzinfo=UTC)


def title_of(address: str, page: HtmlPage) -> str:
    return page.title or last_part(address)[:500]


def document(address: str, page: HtmlPage) -> str:
    return render_document(title_of(address, page), body=page.text)


def normalize(
    address: str,
    provider_item_id: str,
    page: HtmlPage,
    *,
    listed_change: str,
    last_modified: str,
    organization_id: UUID,
    connection_id: UUID,
) -> NormalizedExternalItem:
    access = page_access()
    return NormalizedExternalItem(
        organization_id=organization_id,
        connection_id=connection_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=provider_item_id,
        item_type=ExternalItemType.wiki_page,
        title=title_of(address, page),
        source_url=address,
        # The text alone: a new date, tag, or layout is no change.
        content_hash=hash_text(document(address, page)),
        updated_at=moment(listed_change) or _http_date(last_modified) or _NO_TIME,
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.org_wide,
        acl_hash=access.digest(),
        access=access,
    )


def _http_date(value: str) -> datetime | None:
    try:
        found = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)
