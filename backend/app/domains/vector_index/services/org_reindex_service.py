"""Re-embed an organization into its new embedding generation (1.1.0, R11-08).

``build_org_generation`` runs on the reindex queue (``vector_index.org_build``), bound to the
organization. Per page of indexed documents the building generation does not hold yet:

1. read the document's embeddable chunk rows of the active index versions (no
   re-extraction);
2. reuse vectors already in the target collection, embed the rest with the generation's
   provider and model, and upsert them (deterministic point ids);
3. delete the document's other points in the target and count what is left;
4. in one transaction: the ``org_embedding_generation_documents`` row and the
   ``document.embedding`` usage event (``reason=org_embedding_reindex``).

A kill before step 4 leaves the document without a row, so a rerun redoes only that
document. Documents ingested during the build are picked up because they have no row yet;
a document ingested again loses its row (``forget_document``) and is redone.

When no document is left, the generation becomes ``active`` and the previous one (or the
platform index) ``retired``. Until then every query uses the previous generation. The
previous points are purged after ``ORG_EMBEDDING_RETIRE_GRACE_SECONDS``
(``purge_expired``); a platform generation that is building loses the organization's points
at once, so its verification does not count them.

A build that is superseded (another switch) or cannot finish (``mark_failed``) becomes
``failed``; the points it wrote are purged after the same grace period, and a running build
stops at its next page once its generation is no longer building.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import delete

from app.core.config import settings
from app.core.llm_call_context import llm_usage_ledger
from app.core.logging import get_logger
from app.db.tenant_context import tenant_context_scope
from app.domains.vector_index.repositories import org_generations as repo
from app.domains.vector_index.services import generation_service, org_index_service, qdrant_ops
from app.domains.vector_index.services.generation_service import GenerationTarget
from app.domains.vector_index.services.reindex_service import _read_rows
from app.domains.vector_index.services.target_writer import write_rows
from app.models.org_embedding_generation import OrgEmbeddingGeneration
from app.models.vector_index import VectorIndexGenerationDocument

logger = get_logger("vector_index.org")


class OrgIndexBuildError(RuntimeError):
    """A document whose points in the target do not match its chunk rows (transient)."""


@dataclass
class OrgBuildProgress:
    organization_id: UUID
    generation_id: UUID
    pages: int = 0
    documents_written: int = 0
    finished: bool = False
    activated: bool = False
    skipped_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "organization_id": str(self.organization_id),
            "generation_id": str(self.generation_id),
            "pages": self.pages,
            "documents_written": self.documents_written,
            "finished": self.finished,
            "activated": self.activated,
            "skipped_reason": self.skipped_reason,
        }


def build_marker(generation: int) -> str:
    """``ingest_run_id`` of the points the build writes (stale cleanup keeps only these)."""
    return f"org-index-g{int(generation)}"


def now_utc() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


def _session(organization_id: UUID) -> Any:
    from app.db import session as db_session_module

    session = db_session_module.SessionLocal()
    session.info["organization_id"] = organization_id
    return session


async def _count_target(
    qdrant_service: Any, target: GenerationTarget, document: Any, marker: str
) -> int:
    total = 0
    for version in settings.active_index_versions:
        kwargs = {
            "organization_id": document.organization_id,
            "document_id": document.id,
            "index_version": version,
            "collection_name": target.collection_name,
        }
        await qdrant_service.delete_stale_document_points(**kwargs, ingest_run_id=marker)
        total += int(await qdrant_service.count_document_points(**kwargs))
    return total


async def _build_document(
    *,
    target: GenerationTarget,
    document: Any,
    qdrant_service: Any,
    embedding_service: Any,
    usage_repository: Any,
    reason: str = "org_embedding_reindex",
) -> None:
    assert target.generation_id is not None and target.organization_id is not None
    marker = build_marker(int(target.generation or 0))
    rows, parents = await _read_rows(document.id)
    size = settings.ingest_embed_batch_chunks
    input_tokens = total_tokens = 0
    cost = Decimal("0")
    for start in range(0, len(rows), size):
        batch = rows[start : start + size]
        batch_ids = {row.id for row in batch}
        write = await write_rows(
            qdrant_service=qdrant_service,
            embedding_service=embedding_service,
            target=target,
            document=document,
            rows=batch,
            parent_text={k: v for k, v in parents.items() if k in batch_ids},
            ingest_run_id=marker,
        )
        input_tokens += write.input_tokens
        total_tokens += write.total_tokens
        cost += write.cost
    points = await _count_target(qdrant_service, target, document, marker)
    if points != len(rows):
        raise OrgIndexBuildError(
            f"generation {target.generation} holds {points} points for a document "
            f"with {len(rows)} chunk rows"
        )
    async with _session(target.organization_id) as session, session.begin():
        await repo.record_document(
            session,
            organization_id=target.organization_id,
            generation_id=target.generation_id,
            document_id=document.id,
            point_count=points,
        )
        if total_tokens > 0:
            await usage_repository.create_usage_event(
                session,
                organization_id=document.organization_id,
                user_id=document.uploaded_by_user_id,
                event_type="document.embedding",
                model_name=target.embedding_model,
                input_tokens=input_tokens,
                output_tokens=None,
                cost_usd=cost,
                metadata={
                    "reason": reason,
                    "embedding_provider": target.embedding_provider,
                    "generation": target.generation,
                    "document_id": str(document.id),
                    "chunk_count": len(rows),
                    "total_tokens": total_tokens,
                },
            )


async def _load_row(organization_id: UUID, generation_id: UUID) -> OrgEmbeddingGeneration | None:
    async with _session(organization_id) as session:
        row = await repo.get_for_org(
            session, organization_id=organization_id, generation_id=generation_id
        )
        if row is not None:
            session.expunge(row)
        return row


async def _still_building(organization_id: UUID, generation_id: UUID) -> bool:
    row = await _load_row(organization_id, generation_id)
    return row is not None and row.state == "building"


async def _refresh_progress(organization_id: UUID, generation_id: UUID) -> tuple[int, int]:
    async with _session(organization_id) as session, session.begin():
        total = await repo.count_indexed_documents(session, organization_id=organization_id)
        done = await repo.count_done(
            session, organization_id=organization_id, generation_id=generation_id
        )
        row = await repo.get_for_org(
            session, organization_id=organization_id, generation_id=generation_id
        )
        if row is not None:
            row.documents_total, row.documents_done = total, min(done, total)
    return done, total


async def _drop_platform_building_points(organization_id: UUID, qdrant_service: Any) -> None:
    """A platform generation that is building must not count the organization's points."""
    snapshot = await generation_service.registry.snapshot(force=True)
    if snapshot.building is None:
        return
    await qdrant_service.delete_organization_points(
        collection_name=snapshot.building.collection_name, organization_id=organization_id
    )


async def activate(*, organization_id: UUID, generation_id: UUID, qdrant_service: Any) -> bool:
    """Make the building generation active and retire the previous index; False when the
    generation is no longer building (superseded)."""
    now = now_utc()
    grace = timedelta(seconds=settings.org_embedding_retire_grace_seconds)
    left_platform = False
    async with _session(organization_id) as session, session.begin():
        rows = await repo.list_for_org(session, organization_id=organization_id)
        row = next((r for r in rows if r.id == generation_id), None)
        if row is None or row.state != "building":
            return False
        previous = [r for r in rows if r.state == "active"]
        for old in previous:
            old.state, old.retire_after = "retired", now + grace
        await session.flush()
        row.state, row.activated_at, row.error_code = "active", now, None
        if not previous:
            left_platform = True
            row.platform_purge_after = now + grace
            # The platform index no longer holds this organization.
            await session.execute(
                delete(VectorIndexGenerationDocument).where(
                    VectorIndexGenerationDocument.organization_id == organization_id
                )
            )
    org_index_service.registry.invalidate(organization_id)
    if left_platform and generation_service.configured_alias() is not None:
        await _drop_platform_building_points(organization_id, qdrant_service)
    logger.info(
        "vector_index.org.generation_activated",
        organization_id=str(organization_id),
        generation_id=str(generation_id),
        replaced_platform=left_platform,
    )
    return True


def _purge_due(row: OrgEmbeddingGeneration, moment: datetime) -> bool:
    """A retired or failed generation whose grace period is over (one without a time is due
    at once)."""
    if row.state not in ("retired", "failed"):
        return False
    due = _aware(row.retire_after)
    return due is None or due <= moment


def _platform_due(row: OrgEmbeddingGeneration) -> datetime:
    return _aware(row.platform_purge_after) or now_utc()


async def purge_expired(
    *, organization_id: UUID, qdrant_service: Any, now: datetime | None = None
) -> list[str]:
    """Delete the organization's points of retired and failed generations (and of the
    platform index it left) whose grace period is over; returns the collections purged.

    A collection another live generation still uses (active, building, or retired or failed
    and not due yet) keeps its points: that generation's own purge deletes them later, and
    document deletes reach it meanwhile.
    """
    moment = now or now_utc()
    purged: list[str] = []
    async with _session(organization_id) as session, session.begin():
        rows = await repo.list_for_org(session, organization_id=organization_id)
        due = [r for r in rows if _purge_due(r, moment)]
        # Any row may carry it: a second switch inside the grace period retires the row
        # that replaced the platform index before its platform points are purged.
        platform = {r: _platform_due(r) for r in rows if r.platform_purge_after is not None}
        platform_due = any(at <= moment for at in platform.values())
        left_due = platform_due or any(r.state == "retired" for r in due)
        missing = await _missing_from_active(session, organization_id, rows) if left_due else 0
        if missing:
            # A document is still only in the index the organization left (an ingestion
            # worker with a stale state cache wrote it there): keep that index until
            # ``org_reconcile_service`` has re-embedded it into the active generation.
            due = [r for r in due if r.state != "retired"]
            platform_due = False
            logger.warning(
                "vector_index.org.purge_held",
                organization_id=str(organization_id),
                documents_missing=missing,
            )
        keep = {r.collection_name for r in rows if r.state in repo.LIVE_STATES and r not in due}
        for row in due:
            if row.collection_name not in keep and row.collection_name not in purged:
                await qdrant_service.delete_organization_points(
                    collection_name=row.collection_name, organization_id=organization_id
                )
                purged.append(row.collection_name)
            row.state = "dropped"
        if platform_due:
            for collection in await generation_service.resolve_delete_collections():
                await qdrant_service.delete_organization_points(
                    collection_name=collection, organization_id=organization_id
                )
                purged.append(collection)
            for row in platform:
                row.platform_purge_after = None
    if purged:
        org_index_service.registry.invalidate(organization_id)
        logger.info(
            "vector_index.org.purged",
            organization_id=str(organization_id),
            collections=len(purged),
        )
    return purged


async def _missing_from_active(
    session: Any, organization_id: UUID, rows: list[OrgEmbeddingGeneration]
) -> int:
    """Indexed documents of the organization its active generation does not hold (0 with
    organization keys off, or without an active generation)."""
    active = next((r for r in rows if r.state == "active"), None)
    if active is None or not org_index_service.enabled():
        return 0
    total = await repo.count_indexed_documents(session, organization_id=organization_id)
    done = await repo.count_done(session, organization_id=organization_id, generation_id=active.id)
    return max(0, total - done)


async def missing_from_active(organization_id: UUID) -> int:
    """Indexed documents of the organization its active generation does not hold."""
    async with _session(organization_id) as session:
        rows = await repo.list_for_org(session, organization_id=organization_id)
        return await _missing_from_active(session, organization_id, rows)


async def next_purge_at(organization_id: UUID) -> datetime | None:
    """When the organization's next purge is due, or None when nothing waits for one."""
    async with _session(organization_id) as session:
        rows = await repo.list_for_org(session, organization_id=organization_id)
    times = [_aware(r.retire_after) or now_utc() for r in rows if r.state in ("retired", "failed")]
    times.extend(_platform_due(r) for r in rows if r.platform_purge_after is not None)
    return min(times) if times else None


async def mark_failed(*, organization_id: UUID, generation_id: UUID, error_code: str) -> bool:
    """Stop a building generation that cannot finish (``error_code`` is safe to show); its
    points are purged after the grace period. False when it is no longer building."""
    grace = timedelta(seconds=settings.org_embedding_retire_grace_seconds)
    async with _session(organization_id) as session, session.begin():
        row = await repo.get_for_org(
            session, organization_id=organization_id, generation_id=generation_id
        )
        if row is None or row.state != "building":
            return False
        row.state, row.error_code = "failed", error_code
        row.retire_after = now_utc() + grace
    org_index_service.registry.invalidate(organization_id)
    logger.warning(
        "vector_index.org.build_failed",
        organization_id=str(organization_id),
        generation_id=str(generation_id),
        error_code=error_code,
    )
    return True


async def build_org_generation(
    *,
    organization_id: UUID,
    generation_id: UUID,
    qdrant_service: Any,
    embedding_service: Any,
    usage_repository: Any,
    max_pages: int | None = None,
) -> OrgBuildProgress:
    """Run pages of the re-embed job; activate the generation when no document is left."""
    progress = OrgBuildProgress(organization_id=organization_id, generation_id=generation_id)
    with tenant_context_scope(organization_id):
        await purge_expired(organization_id=organization_id, qdrant_service=qdrant_service)
        row = await _load_row(organization_id, generation_id)
        if row is None or row.state != "building":
            progress.finished = True
            progress.skipped_reason = "not_building"
            return progress
        target = org_index_service.to_target(row)
        await qdrant_ops.create_collection(
            row.collection_name,
            vector_size=int(row.vector_size),
            distance=settings.qdrant_distance.value,
        )
        page_size = settings.vector_index_build_batch_documents
        while max_pages is None or progress.pages < max_pages:
            if progress.pages and not await _still_building(organization_id, generation_id):
                # Superseded mid-run: stop writing into a generation that will be purged.
                progress.finished = True
                progress.skipped_reason = "not_building"
                return progress
            async with _session(organization_id) as session:
                page = await repo.pending_documents(
                    session,
                    organization_id=organization_id,
                    generation_id=generation_id,
                    limit=page_size,
                )
            if not page:
                progress.finished = True
                break
            for document in page:
                # R11-10: the document's usage row says which key paid for its embeddings.
                with llm_usage_ledger():
                    await _build_document(
                        target=target,
                        document=document,
                        qdrant_service=qdrant_service,
                        embedding_service=embedding_service,
                        usage_repository=usage_repository,
                    )
                progress.documents_written += 1
            progress.pages += 1
            done, total = await _refresh_progress(organization_id, generation_id)
            logger.info(
                "vector_index.org.build_progress",
                organization_id=str(organization_id),
                generation=row.generation,
                documents_done=done,
                documents_total=total,
            )
        if progress.finished:
            await _refresh_progress(organization_id, generation_id)
            progress.activated = await activate(
                organization_id=organization_id,
                generation_id=generation_id,
                qdrant_service=qdrant_service,
            )
    return progress
