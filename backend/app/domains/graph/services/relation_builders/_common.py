"""Shared helpers of the metadata relation builders (R14-03)."""

from __future__ import annotations

import uuid

from app.core.config import settings
from app.models.enums import DocumentStatus

# Documents on their way out are not endpoints of relations (R14-04 removes their edges).
INACTIVE_STATUSES: tuple[str, ...] = (
    DocumentStatus.deleted.value,
    DocumentStatus.deleting.value,
    DocumentStatus.delete_requested.value,
)

_TOPIC_NAMESPACE = uuid.UUID("0f8b6a52-3c1e-5d47-9a63-2e7c1b4d8f90")
_FOLDER_NAMESPACE = uuid.UUID("5c2e9d14-7a3b-5f68-8e21-4b9a0d6c3e75")


def max_relations() -> int:
    """Most relations one builder returns for one document."""
    return int(settings.graph_relations_max_per_builder)


def cap[T](items: list[T]) -> list[T]:
    return items[: max_relations()]


def topic_id(organization_id: str, field_key: str, value: str) -> str:
    """Stable id of a taxonomy value; case differences do not make a second topic."""
    key = f"{organization_id}::{field_key.casefold()}::{value.strip().casefold()}"
    return str(uuid.uuid5(_TOPIC_NAMESPACE, key))


def folder_id(organization_id: str, connection_id: str, provider_item_id: str) -> str:
    """Stable id of a connector folder, derived from where it lives (no folder row needed)."""
    key = f"{organization_id}::{connection_id}::{provider_item_id}"
    return str(uuid.uuid5(_FOLDER_NAMESPACE, key))
