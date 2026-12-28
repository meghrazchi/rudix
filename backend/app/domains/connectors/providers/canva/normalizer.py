"""Pure functions: Canva JSON to ``NormalizedExternalItem``.

The Connect API does not say who may open a design or a folder, so every item is ``unknown``,
which is closed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER_KEY = "canva"
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MAX_TITLE = 1000


@dataclass(frozen=True)
class SyncScope:
    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None


def clean_title(value: object, fallback: str) -> str:
    text = value if isinstance(value, str) else ""
    # Control characters and lone surrogates cannot be stored.
    text = "".join(c if c.isprintable() else " " for c in text)
    return text[:_MAX_TITLE].strip() or fallback


def parse_time(value: object) -> datetime:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return EPOCH
    try:
        return datetime.fromtimestamp(value, tz=UTC)
    except (ValueError, OverflowError, OSError):
        return EPOCH


def signature(design: dict[str, Any], folder: str) -> str:
    """Changes when the design was edited, renamed, or moved."""
    return hash_dict([design.get("updated_at"), design.get("title"), folder])[:16]


def design_item(scope: SyncScope, design: dict[str, Any], folder: str) -> NormalizedExternalItem:
    """The hash comes from the listing: exporting a design to compare it would use quota."""
    design_id = str(design["id"])
    access = ItemAccess.unknown()
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=design_id,
        item_type=ExternalItemType.cloud_file,
        title=clean_title(design.get("title"), "Untitled design"),
        # The addresses in the answer work for one person and run out, so none is kept.
        source_url=f"https://www.canva.com/design/{design_id}",
        content_hash=hash_dict({"design": design_id, "at": design.get("updated_at")}),
        updated_at=parse_time(design.get("updated_at")),
        sync_version=1,
        provider_parent_id=folder,
        mime_type="application/pdf",
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        access=access,
    )
