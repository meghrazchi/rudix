"""Keep a document's stored relations in step with Postgres (R14-02).

``sync_document(session, organization_id, document_id)`` asks every registered builder for
the relations Postgres implies for the document, reads the relations of the same types that
touch the document in the graph, and writes only the difference: new or changed relations
are upserted, relations Postgres no longer implies are deleted, equal ones are left alone.
A retry after success therefore writes nothing, and a retry after a failed batch writes only
what is still missing. Relation ids are deterministic (UUID5), so nothing is duplicated.

Rules that keep a sync safe:

- Everything is scoped to one organization: the document is looked up in that
  organization, the graph read binds it, and a builder row naming another organization is
  dropped (counted as ``rejected``) before anything is written.
- A builder owns its ``relation_types`` and must return every relation of those types that
  touches the document, in either direction. Only those types are diffed, so relations
  built elsewhere (for example similarity) are never removed by another builder's sync.
- A builder may set ``outgoing_only = True`` (``references``, R14-05): its relations are
  directed and each is owned by its start document. Such a builder returns only the
  document's outgoing relations; a row of its types that does not start at the document is
  dropped (``rejected``), and a stored relation of its types that ends at the document is
  neither written nor deleted by this document's sync (the start document's sync owns it).
  When the document is missing or on its way out, every relation touching it is deleted.
- A builder that fails keeps its types out of the diff for that run: its relations are
  neither written nor deleted, and the result is ``partial``.
- A failed graph read writes nothing (``failed``): an unreadable graph is not an empty one.
- A document missing from the organization, or on its way out (``delete_requested``,
  ``deleting``, ``deleted``; R14-04), has no desired relations, so a sync removes the
  relations still attached to it and never recreates a deleted document's node.

``created``, ``updated`` and ``deleted`` count rows whose write batch committed; rows of a
failed batch show up only in ``failed_batches`` (and are written by the next sync). Each
repository call carries one batch, so a batch's rows are known to be in or out together.

After a sync that wrote or deleted anything, the graph version (R14-07) of the document and
of every other document at an end of a changed relation is bumped, which orphans their
cached relation reads.

Where relations are kept: the ``document_relations`` table (the default, every
installation), and Neo4j as well while ``ENTERPRISE_GRAPH_ENABLED`` is on. The builders run
once and each store gets its own difference. The first store is the one that is read, so it
gives the counts and the ``failed`` status; a problem with the Neo4j copy is ``partial``.

Deletes are scoped to relations with the document as an endpoint. A relation between two
other nodes (``CHILD_OF`` between folders) is looked up by id, so it is written only when
missing or changed, and is never deleted by a document sync.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_workers import record_graph_relations_deleted, record_graph_relations_written
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.graph.repositories.batch_writes import batch_size
from app.domains.graph.repositories.document_graph_versions import (
    bump_document_graph_versions,
)
from app.domains.graph.repositories.document_relation_repository import (
    DocumentRelationRepository,
    StoredRelation,
)
from app.domains.graph.repositories.stored_relation_repository import StoredRelationRepository
from app.domains.graph.schemas.document_relations import (
    INACTIVE_DOCUMENT_STATUSES,
    DocumentRelation,
    DocumentRelationType,
    RelationSyncResult,
    RelationSyncStatus,
)
from app.models.document import Document

logger = get_logger("graph.services.relation")


class RelationBuilder(Protocol):
    """Computes, from Postgres, the relations of ``relation_types`` touching a document."""

    name: str
    relation_types: tuple[DocumentRelationType, ...]

    async def build(
        self, session: AsyncSession, document: Document
    ) -> Sequence[DocumentRelation]: ...


RelationStore = DocumentRelationRepository | StoredRelationRepository


def _same(stored: StoredRelation, wanted: DocumentRelation) -> bool:
    if stored.source != wanted.source.value or stored.confidence is None:
        return False
    if not math.isclose(stored.confidence, wanted.confidence, abs_tol=1e-9):
        return False
    wanted_props = {k: v for k, v in wanted.properties.items() if v is not None}
    return stored.properties == wanted_props


def _document_endpoints(relation: DocumentRelation) -> tuple[str, ...]:
    from_label, to_label = relation.endpoint_labels
    return tuple(
        key
        for label, key in ((from_label, relation.from_id), (to_label, relation.to_id))
        if label == "Document"
    )


def _touches(relation: DocumentRelation, document_id: str) -> bool:
    from_label, to_label = relation.endpoint_labels
    return (from_label == "Document" and relation.from_id == document_id) or (
        to_label == "Document" and relation.to_id == document_id
    )


class GraphRelationService:
    def __init__(
        self,
        builders: Sequence[RelationBuilder] = (),
        *,
        repository: DocumentRelationRepository | None = None,
        documents: DocumentRepository | None = None,
    ) -> None:
        self._builders = tuple(builders)
        # Directed types whose relations belong to their start document (R14-05).
        self._outgoing_only = frozenset(
            t
            for builder in self._builders
            if getattr(builder, "outgoing_only", False)
            for t in builder.relation_types
        )
        self._repository = repository
        self._documents = documents or DocumentRepository()

    @property
    def relation_types(self) -> tuple[DocumentRelationType, ...]:
        """Every type some builder owns (the types a sync diffs)."""
        owned = {t for builder in self._builders for t in builder.relation_types}
        return tuple(t for t in DocumentRelationType if t in owned)

    def _stores(self, session: AsyncSession) -> list[RelationStore]:
        """The stores to keep in step, the one that is read first."""
        if self._repository is not None:
            return [self._repository]
        stores: list[RelationStore] = []
        if settings.document_relations_enabled:
            stores.append(StoredRelationRepository(session))
        if settings.enterprise_graph_enabled or not stores:
            stores.append(DocumentRelationRepository())
        return stores

    async def sync_document(
        self, session: AsyncSession, organization_id: UUID, document_id: UUID
    ) -> RelationSyncResult:
        org, doc = str(organization_id), str(document_id)
        result = RelationSyncResult(
            organization_id=org, document_id=doc, status=RelationSyncStatus.SYNCED
        )
        primary, *copies = self._stores(session)
        if not primary.is_available():
            result.status = RelationSyncStatus.GRAPH_UNAVAILABLE
            return result

        document = await self._documents.get_document(
            session, document_id=document_id, organization_id=organization_id
        )
        result.document_found = document is not None
        if document is not None and document.status in INACTIVE_DOCUMENT_STATUSES:
            document = None
        desired, types, failed_builders = await self._desired(session, document, org, result)

        # A gone document keeps nothing, so its incoming relations are deleted too.
        foreign = self._outgoing_only if document is not None else frozenset()
        if not await self._write_store(primary, result, desired, types, foreign):
            result.status = RelationSyncStatus.FAILED
            self._log(result, failed_builders)
            return result
        copies_ok = True
        for copy in copies:
            other = RelationSyncResult(
                organization_id=org, document_id=doc, status=RelationSyncStatus.SYNCED
            )
            written = copy.is_available() and await self._write_store(
                copy, other, desired, types, foreign
            )
            copies_ok = copies_ok and written and not other.failed_batches
        if failed_builders or result.failed_batches or not copies_ok:
            result.status = RelationSyncStatus.PARTIAL
        self._log(result, failed_builders)
        return result

    async def _write_store(
        self,
        store: RelationStore,
        result: RelationSyncResult,
        desired: dict[str, DocumentRelation],
        types: list[DocumentRelationType],
        foreign: frozenset[DocumentRelationType],
    ) -> bool:
        """Bring one store in step; ``False`` when it could not be read."""
        org, doc = result.organization_id, result.document_id
        kept = getattr(store, "types", None)
        if kept is not None:
            types = [t for t in types if t in kept]
            desired = {i: row for i, row in desired.items() if row.relation_type in kept}
        stored = await self._stored(store, org, doc, desired, types)
        if stored is None:
            return False
        touched = await self._apply(store, org, desired, stored, result, foreign)
        if result.created or result.updated or result.deleted:
            # R14-07: orphan the cached reads of every document whose relations changed.
            await bump_document_graph_versions(org, {doc, *touched})
        return True

    async def _desired(
        self,
        session: AsyncSession,
        document: Document | None,
        org: str,
        result: RelationSyncResult,
    ) -> tuple[dict[str, DocumentRelation], list[DocumentRelationType], int]:
        types = set(self.relation_types)
        desired: dict[str, DocumentRelation] = {}
        failed = 0
        if document is None:
            return desired, sorted(types), failed
        doc = str(document.id)
        for builder in self._builders:
            try:
                rows = await builder.build(session, document)
            except Exception as exc:
                failed += 1
                # Keep this builder's relations as they are rather than delete them.
                types.difference_update(builder.relation_types)
                logger.warning(
                    "graph.relation_sync.builder_failed",
                    organization_id=org,
                    document_id=str(document.id),
                    builder=builder.name,
                    error=exc.__class__.__name__,
                )
                continue
            for row in rows:
                if (
                    row.organization_id != org
                    or row.relation_type not in builder.relation_types
                    or (row.relation_type in self._outgoing_only and row.from_id != doc)
                ):
                    result.rejected += 1
                    continue
                current = desired.get(row.relation_id)
                if current is None or row.confidence > current.confidence:
                    desired[row.relation_id] = row
        # A failed builder's types may also be owned by another builder; drop them all.
        desired = {rid: row for rid, row in desired.items() if row.relation_type in types}
        return desired, sorted(types), failed

    async def _stored(
        self,
        store: RelationStore,
        org: str,
        doc: str,
        desired: dict[str, DocumentRelation],
        types: list[DocumentRelationType],
    ) -> list[StoredRelation] | None:
        """The store's side of the diff, or ``None`` when it could not be read."""
        stored = await store.list_document_relations(
            organization_id=org, document_id=doc, relation_types=types
        )
        detached: dict[DocumentRelationType, list[str]] = {}
        for relation in desired.values():
            if not _touches(relation, doc):
                detached.setdefault(relation.relation_type, []).append(relation.relation_id)
        if stored is None or not detached:
            return stored
        by_id = await store.get_relations(organization_id=org, relation_ids=detached)
        return None if by_id is None else stored + by_id

    async def _apply(
        self,
        store: RelationStore,
        org: str,
        desired: dict[str, DocumentRelation],
        stored: list[StoredRelation],
        result: RelationSyncResult,
        foreign: frozenset[DocumentRelationType] = frozenset(),
    ) -> set[str]:
        """Write the delta; returns the other documents of the relations written or deleted.

        A stored relation of a ``foreign`` type that does not start at the document belongs
        to its start document's sync: it is left alone.
        """
        current = {relation.relation_id: relation for relation in stored}
        touched: set[str] = set()
        # (row, is_new) per type; counted only once its batch has committed.
        upserts: dict[DocumentRelationType, list[tuple[dict[str, Any], bool]]] = {}
        for relation_id, wanted in desired.items():
            existing = current.get(relation_id)
            if existing is not None and _same(existing, wanted):
                result.unchanged += 1
                continue
            removed = frozenset(existing.properties) - set(wanted.properties) if existing else None
            touched.update(_document_endpoints(wanted))
            upserts.setdefault(wanted.relation_type, []).append(
                (wanted.write_params(removed or frozenset()), existing is None)
            )
        deletes: dict[DocumentRelationType, list[str]] = {}
        for relation_id, existing in current.items():
            if existing.relation_type in foreign and existing.starts_here is False:
                continue
            if relation_id not in desired:
                deletes.setdefault(existing.relation_type, []).append(relation_id)
                if existing.other_document_id:
                    touched.add(existing.other_document_id)

        size = batch_size()
        for relation_type, entries in upserts.items():
            for start in range(0, len(entries), size):
                batch = entries[start : start + size]
                written = await store.upsert_relations(
                    organization_id=org,
                    relation_type=relation_type,
                    rows=[row for row, _new in batch],
                )
                if self._committed(result, written):
                    created = sum(1 for _row, new in batch if new)
                    result.created += created
                    result.updated += len(batch) - created
                    record_graph_relations_written(
                        relation_type.value, created=created, updated=len(batch) - created
                    )
        for relation_type, relation_ids in deletes.items():
            for start in range(0, len(relation_ids), size):
                batch_ids = relation_ids[start : start + size]
                written = await store.delete_relations(
                    organization_id=org, relation_type=relation_type, relation_ids=batch_ids
                )
                if self._committed(result, written):
                    result.deleted += len(batch_ids)
                    record_graph_relations_deleted(relation_type.value, len(batch_ids))
        return touched

    @staticmethod
    def _committed(result: RelationSyncResult, written: int) -> bool:
        """Record one batch (at most ``batch_size()`` rows, so one transaction)."""
        if written:
            result.write_batches += 1
            return True
        result.failed_batches += 1
        return False

    @staticmethod
    def _log(result: RelationSyncResult, failed_builders: int) -> None:
        logger.info(
            "graph.relation_sync.completed",
            organization_id=result.organization_id,
            document_id=result.document_id,
            status=result.status.value,
            document_found=result.document_found,
            created=result.created,
            updated=result.updated,
            deleted=result.deleted,
            unchanged=result.unchanged,
            rejected=result.rejected,
            failed_builders=failed_builders,
            write_batches=result.write_batches,
            failed_batches=result.failed_batches,
        )
