"""Document relation edge model (R14-02).

A ``DocumentRelation`` is one edge of the document relationship graph: a type from the
fixed vocabulary, two endpoints identified by their keys, the source that produced it, a
confidence, and a few scalar properties. Endpoint labels are not input: they follow from
the type (``RELATION_ENDPOINTS``), so Cypher only ever interpolates labels and types from
this module. ``relation_id`` is a UUID5 of organization, type and endpoints, so the same
relation always gets the same id. Symmetric types are stored once, smaller id first.

Postgres stays the source of truth; these rows carry identifiers and small values only,
never document text.
"""

from __future__ import annotations

import math
import re
import uuid
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import DocumentStatus

# Documents on their way out: never an endpoint of a relation (R14-04 removes their edges).
INACTIVE_DOCUMENT_STATUSES: tuple[str, ...] = (
    DocumentStatus.deleted.value,
    DocumentStatus.deleting.value,
    DocumentStatus.delete_requested.value,
)


class DocumentRelationType(StrEnum):
    """Mirrors ``schema.DOCUMENT_RELATIONSHIP_TYPES`` (migrations 0005, 0006); a test checks."""

    HAS_CHUNK = "HAS_CHUNK"
    VERSION_OF = "VERSION_OF"
    SUPERSEDES = "SUPERSEDES"
    DUPLICATE_OF = "DUPLICATE_OF"
    NEAR_DUPLICATE_OF = "NEAR_DUPLICATE_OF"
    IN_COLLECTION = "IN_COLLECTION"
    IN_FOLDER = "IN_FOLDER"
    CHILD_OF = "CHILD_OF"
    HAS_TOPIC = "HAS_TOPIC"
    REFERENCES = "REFERENCES"
    SIMILAR_TO = "SIMILAR_TO"
    SHARES_ENTITY = "SHARES_ENTITY"
    CO_CITED_WITH = "CO_CITED_WITH"
    AMENDS = "AMENDS"
    PART_OF = "PART_OF"
    SHARES_IDENTIFIER = "SHARES_IDENTIFIER"


class RelationSource(StrEnum):
    METADATA = "metadata"
    TEXT = "text"
    SIMILARITY = "similarity"
    USAGE = "usage"
    LLM = "llm"


# (from label, to label) per type. Labels are keyed in ``schema.NODE_KEYS``.
RELATION_ENDPOINTS: dict[DocumentRelationType, tuple[str, str]] = {
    DocumentRelationType.HAS_CHUNK: ("Document", "Chunk"),
    DocumentRelationType.IN_COLLECTION: ("Document", "Collection"),
    DocumentRelationType.IN_FOLDER: ("Document", "Folder"),
    DocumentRelationType.CHILD_OF: ("Folder", "Folder"),
    DocumentRelationType.HAS_TOPIC: ("Document", "Topic"),
    **{
        t: ("Document", "Document")
        for t in (
            DocumentRelationType.VERSION_OF,
            DocumentRelationType.SUPERSEDES,
            DocumentRelationType.DUPLICATE_OF,
            DocumentRelationType.NEAR_DUPLICATE_OF,
            DocumentRelationType.REFERENCES,
            DocumentRelationType.SIMILAR_TO,
            DocumentRelationType.SHARES_ENTITY,
            DocumentRelationType.CO_CITED_WITH,
            DocumentRelationType.AMENDS,
            DocumentRelationType.PART_OF,
            DocumentRelationType.SHARES_IDENTIFIER,
        )
    },
}

# Stored once with the smaller id first and queried without direction.
SYMMETRIC_RELATION_TYPES: frozenset[DocumentRelationType] = frozenset(
    {
        DocumentRelationType.SIMILAR_TO,
        DocumentRelationType.SHARES_ENTITY,
        DocumentRelationType.CO_CITED_WITH,
        DocumentRelationType.NEAR_DUPLICATE_OF,
        DocumentRelationType.SHARES_IDENTIFIER,
    }
)

# Properties every relationship carries; ``properties`` may not overwrite them.
BASE_RELATION_FIELDS: frozenset[str] = frozenset(
    {"organization_id", "relation_id", "source", "confidence", "created_at", "updated_at"}
)

MAX_RELATION_PROPERTIES = 16
MAX_PROPERTY_LIST_ITEMS = 32
MAX_PROPERTY_STRING_LENGTH = 512

_PROPERTY_KEY = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_RELATION_NAMESPACE = uuid.UUID("6a1d9c3e-4f2b-5e8a-9c7d-1b2e3f4a5d6c")

Scalar = str | int | float | bool
PropertyValue = Scalar | list[Scalar] | None


def relation_id_for(
    organization_id: str, relation_type: DocumentRelationType, from_id: str, to_id: str
) -> str:
    """Deterministic id: UUID5 of organization, type and (already ordered) endpoints."""
    key = "::".join((organization_id, relation_type.value, from_id, to_id))
    return str(uuid.uuid5(_RELATION_NAMESPACE, key))


def _check_value(key: str, value: Any) -> PropertyValue:
    if value is None or isinstance(value, bool | int):
        return value  # type: ignore[no-any-return]
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"property {key!r} must be finite")
        return value
    if isinstance(value, str):
        if len(value) > MAX_PROPERTY_STRING_LENGTH:
            raise ValueError(f"property {key!r} is too long")
        return value
    # The field type already admits only scalars and lists of scalars.
    if len(value) > MAX_PROPERTY_LIST_ITEMS:
        raise ValueError(f"property {key!r} has too many items")
    # Neo4j stores only homogeneous lists, and one rejected row fails its whole batch.
    # ``bool`` is its own type here, and ints and floats are not mixed.
    if len({type(item) for item in value}) > 1:
        raise ValueError(f"property {key!r} must hold items of one type")
    for item in value:
        _check_value(key, item)
    return value  # type: ignore[no-any-return]


class DocumentRelation(BaseModel):
    """One document relationship edge, ready to be written to the graph."""

    model_config = ConfigDict(frozen=True)

    organization_id: str = Field(min_length=1, max_length=64)
    relation_type: DocumentRelationType
    from_id: str = Field(min_length=1, max_length=128, description="Key of the start node.")
    to_id: str = Field(min_length=1, max_length=128, description="Key of the end node.")
    source: RelationSource
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    properties: dict[str, PropertyValue] = Field(default_factory=dict)
    relation_id: str = Field(default="", description="Computed; any given value is replaced.")

    @field_validator("organization_id", "from_id", "to_id", mode="before")
    @classmethod
    def _stringify(cls, value: Any) -> Any:
        return str(value) if isinstance(value, uuid.UUID) else value

    @field_validator("properties")
    @classmethod
    def _check_properties(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > MAX_RELATION_PROPERTIES:
            raise ValueError("too many relation properties")
        for key, item in value.items():
            if not _PROPERTY_KEY.match(key):
                raise ValueError("relation property names must be lower_snake_case")
            if key in BASE_RELATION_FIELDS:
                raise ValueError(f"property {key!r} is reserved")
            _check_value(key, item)
        return value

    @model_validator(mode="after")
    def _canonicalize(self) -> DocumentRelation:
        from_id, to_id = self.from_id, self.to_id
        if self.relation_type in SYMMETRIC_RELATION_TYPES:
            if from_id == to_id:
                raise ValueError("a symmetric relation needs two different documents")
            from_id, to_id = sorted((from_id, to_id))
        elif (
            from_id == to_id
            and RELATION_ENDPOINTS[self.relation_type][0]
            == (RELATION_ENDPOINTS[self.relation_type][1])
        ):
            raise ValueError("a relation cannot point at its own start node")
        object.__setattr__(self, "from_id", from_id)
        object.__setattr__(self, "to_id", to_id)
        object.__setattr__(
            self,
            "relation_id",
            relation_id_for(self.organization_id, self.relation_type, from_id, to_id),
        )
        return self

    @property
    def endpoint_labels(self) -> tuple[str, str]:
        return RELATION_ENDPOINTS[self.relation_type]

    def write_params(self, removed_properties: frozenset[str] = frozenset()) -> dict[str, Any]:
        """Row for the ``UNWIND`` upsert; removed keys are set to null (Neo4j drops them)."""
        properties: dict[str, Any] = {key: None for key in removed_properties}
        properties.update(self.properties)
        return {
            "relation_id": self.relation_id,
            "from_id": self.from_id,
            "to_id": self.to_id,
            "source": self.source.value,
            "confidence": self.confidence,
            "properties": properties,
        }


class RelationSyncStatus(StrEnum):
    SYNCED = "synced"  # every needed write committed (or nothing was needed)
    PARTIAL = "partial"  # at least one write batch failed; a retry finishes the delta
    FAILED = "failed"  # the current graph state could not be read; nothing was written
    GRAPH_UNAVAILABLE = "graph_unavailable"


class RelationSyncResult(BaseModel):
    """Counts only: no ids beyond the document's, no names, no text.

    ``created``, ``updated`` and ``deleted`` count committed rows; a failed batch adds to
    ``failed_batches`` only.
    """

    organization_id: str
    document_id: str
    status: RelationSyncStatus
    document_found: bool = True
    created: int = 0
    updated: int = 0
    deleted: int = 0
    unchanged: int = 0
    rejected: int = Field(
        default=0, description="Builder rows dropped for naming another organization."
    )
    write_batches: int = 0
    failed_batches: int = 0
