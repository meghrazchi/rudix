"""Pure functions: the page tree of a space to items and their text."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from app.domains.connectors.providers.gitbook.access import valid_id
from app.domains.connectors.providers.gitbook.conditions import without_conditional_blocks
from app.domains.connectors.providers.gitbook.registration import PROVIDER_KEY
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.sdk.transcript import render_document
from app.domains.connectors.services.provider_adapter import ConnectorContentError
from app.models.enums import ExternalItemType

APP_HOST = "app.gitbook.com"
MAX_PATH = 1000
UNTITLED = "Untitled page"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Scope:
    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None


@dataclass(frozen=True)
class Page:
    id: str
    title: str
    # Space title, then the titles of the pages above.
    path: str
    parent_id: str | None
    updated: str | None
    url: str | None
    # Shown to some visitors only (adaptive content), itself or a page above it.
    conditional: bool


def storable(text: str) -> str:
    """Without zero characters and half emoji, which no database or file takes."""
    return text.replace("\x00", "").encode("utf-8", "replace").decode()


def title_of(row: Mapping[str, Any], fallback: str) -> str:
    value = row.get("title")
    text = " ".join(storable(value).split()) if isinstance(value, str) else ""
    return text[:1024].strip() or fallback


def app_url(row: Mapping[str, Any]) -> str | None:
    urls = row.get("urls")
    value = urls.get("app") if isinstance(urls, Mapping) else None
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    return value if parts.scheme == "https" and parts.netloc == APP_HOST else None


def _time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        found = datetime.fromisoformat(value)
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def document_pages(tree: list[Any], space_title: str) -> list[Page]:
    """Every page with content, sorted by id. Groups only name the path; links are skipped."""
    found: dict[str, Page] = {}
    stack: list[tuple[Any, str, str | None, bool]] = [
        (node, space_title, None, False) for node in tree
    ]
    while stack:
        node, path, parent, conditional = stack.pop()
        if not isinstance(node, Mapping):
            continue
        page_id = valid_id(node.get("id"))
        title = title_of(node, UNTITLED)
        conditional = conditional or bool(node.get("condition"))
        if page_id is not None and node.get("type") == "document":
            updated = node.get("updatedAt")
            found[page_id] = Page(
                id=page_id,
                title=title,
                path=path,
                parent_id=parent,
                updated=updated if isinstance(updated, str) else None,
                url=app_url(node),
                conditional=conditional,
            )
            parent = page_id
        children = node.get("pages") or []
        if not isinstance(children, list):
            # The pages below are unread, which is not the same as deleted.
            raise ConnectorContentError("The GitBook page list is not a list.")
        if children:
            below = f"{path} / {title}"[:MAX_PATH]
            stack += [(child, below, parent, conditional) for child in children]
    return [found[key] for key in sorted(found)]


def item_id(space_id: str, page_id: str) -> str:
    return f"{space_id}:{page_id}"


def split_item_id(value: str) -> tuple[str, str] | None:
    space, _, page = value.partition(":")
    if valid_id(space) is None or valid_id(page) is None:
        return None
    return space, page


def page_item(
    scope: Scope,
    organization: str,
    space: Mapping[str, Any],
    page: Page,
    access: ItemAccess,
) -> NormalizedExternalItem:
    space_id = str(space["id"])
    # A page that was never edited has no time; the revision of its space stands in.
    version = page.updated or f"revision:{space.get('revision')}"
    fallback = f"https://{APP_HOST}/o/{organization}/s/{space_id}/"
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=item_id(space_id, page.id),
        provider_parent_id=item_id(space_id, page.parent_id) if page.parent_id else space_id,
        root_provider_item_id=space_id,
        item_type=ExternalItemType.wiki_page,
        title=page.title,
        source_url=page.url or app_url(space) or fallback,
        content_hash=hash_dict(
            {"id": page.id, "title": page.title, "path": page.path, "version": version}
        ),
        updated_at=_time(page.updated) or _time(space.get("updatedAt")) or _EPOCH,
        sync_version=1,
        mime_type="text/plain",
        metadata={"path": page.path, "conditional": page.conditional},
        access=access,
    )


def page_text(record: Mapping[str, Any], path: str) -> str:
    """Without the blocks that only some visitors of a site get to see: the page may be open to
    everyone now or later, and its readers can be written without reading its text again."""
    body = record.get("markdown")
    return render_document(
        title_of(record, UNTITLED),
        fields={"Path": path},
        body=without_conditional_blocks(storable(body)) if isinstance(body, str) else "",
    )
