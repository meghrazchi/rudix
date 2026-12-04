"""Vector index generation tasks (R06-08).

- ``vector_index.build`` (queue ``CELERY_QUEUE_DOCUMENTS_REINDEX``): runs up to
  ``VECTOR_INDEX_BUILD_MAX_PAGES_PER_TASK`` pages of the build from the generation's
  cursor, then re-enqueues itself until the walk is done and verified. The cursor lives in
  ``vector_index_generations.build_cursor``, so a redelivery, retry, or killed worker
  continues where the last committed document left off. Cross-tenant: it carries no
  ``organization_id``; each document is bound to its own tenant inside the build.
- ``vector_index.drop_retired`` (beat ``vector-index-drop-retired``, daily): deletes
  collections of retired generations past ``QDRANT_RETIRED_GRACE_HOURS``, only when
  ``VECTOR_INDEX_AUTO_DROP_RETIRED`` is true and the alias is configured.

- ``vector_index.org_build`` (queue ``CELERY_QUEUE_DOCUMENTS_REINDEX``, R11-08): re-embeds one
  organization into the generation its owner chose (``org_reindex_service``), bound to that
  organization, re-enqueuing itself until the generation is active; then schedules
  ``vector_index.org_purge`` once ``VECTOR_INDEX_REGISTRY_CACHE_SECONDS`` have passed.
  A permanent error, or a transient one once its retries are exhausted, marks the
  generation ``failed`` (``embedding_failed`` or ``build_incomplete``) so it does not stay
  ``building``; its points are purged after the grace period.
- ``vector_index.org_purge``: first re-embeds into the active generation every indexed
  document it does not hold (``org_reconcile_service``: a stale ingestion worker may have
  written one only to the index the organization left), then deletes the organization's
  points of the index it left, and of failed builds, once the grace period is over (the
  purge part also runs at the start of every ``org_build``). The left index is kept while a
  document is still missing. While something still waits it schedules itself again: at its
  due time, or, when held back, soon while the reconcile has pages to go and after
  ``ORG_EMBEDDING_RETIRE_GRACE_SECONDS`` otherwise.

Embedding, Qdrant and usage collaborators are the ingestion worker's
(``app.workers.ingestion.deps.current_deps()``), so tests rebind them in one place.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.ai.providers.errors import (
    ProviderQuotaExceededError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.domains.documents.services.embedding_service import TransientEmbeddingError
from app.domains.vector_index.services import (
    lifecycle_service,
    org_reconcile_service,
    org_reindex_service,
    reindex_service,
)
from app.domains.vector_index.services.generation_service import configured_alias
from app.workers.async_runtime import run_async
from app.workers.base_task import PermanentTaskError, RudixTask, TransientTaskError
from app.workers.celery_app import celery_app

BUILD_TASK_NAME = "vector_index.build"
DROP_TASK_NAME = "vector_index.drop_retired"
ORG_BUILD_TASK_NAME = "vector_index.org_build"
ORG_PURGE_TASK_NAME = "vector_index.org_purge"

# Errors an ``org_build`` retries; anything else stops the generation at once. The
# embedding service wraps provider errors it gave up on in ``TransientEmbeddingError``
# (``PermanentEmbeddingError`` and dimension errors stay permanent); Qdrant transport errors
# and its 5xx and 429 answers (``_org_build_transient``) are retried too.
_ORG_BUILD_TRANSIENT = (
    org_reindex_service.OrgIndexBuildError,
    TransientEmbeddingError,
    ProviderUnavailableError,
    ProviderTimeoutError,
    ProviderQuotaExceededError,
    ResponseHandlingException,
    httpx.TransportError,
    ConnectionError,
    TimeoutError,
    OSError,
)


def _org_build_transient(exc: BaseException) -> bool:
    """True for an error an ``org_build`` retries (``UnexpectedResponse`` by status code)."""
    if isinstance(exc, UnexpectedResponse):
        status = exc.status_code or 0
        return status >= 500 or status == 429
    return isinstance(exc, _ORG_BUILD_TRANSIENT)


_logger = get_logger("vector_index")


async def run_build(
    *, generation: int | None = None, max_pages: int | None = None
) -> reindex_service.BuildProgress:
    from app.workers.ingestion.deps import current_deps

    deps = current_deps()
    return await reindex_service.build_generation(
        qdrant_service=deps.qdrant_service,
        embedding_service=deps.embedding_service,
        usage_repository=deps.usage_repository,
        generation=generation,
        max_pages=max_pages,
    )


@celery_app.task(name=BUILD_TASK_NAME, bind=True, base=RudixTask, ignore_result=True)
def build_vector_index(
    self: RudixTask, generation: int | None = None, max_pages: int | None = None
) -> dict[str, Any]:
    pages = int(max_pages or settings.vector_index_build_max_pages_per_task)
    try:
        progress = run_async(run_build(generation=generation, max_pages=pages))
    except lifecycle_service.VectorIndexLifecycleError as exc:
        _logger.warning("vector_index.build.skipped", reason=exc.code)
        raise PermanentTaskError(exc.code) from exc
    except reindex_service.VectorIndexBuildError as exc:
        raise TransientTaskError("vector index build document mismatch") from exc
    if not progress.finished:
        build_vector_index.apply_async(
            kwargs={"generation": progress.generation, "max_pages": pages}
        )
    return progress.as_dict()


async def run_drop_retired() -> list[int]:
    return await lifecycle_service.drop_retired(dry_run=False)


@celery_app.task(name=DROP_TASK_NAME, bind=True, base=RudixTask, ignore_result=True)
def drop_retired_vector_indexes(self: RudixTask) -> dict[str, Any]:
    if not settings.vector_index_auto_drop_retired or configured_alias() is None:
        return {"dropped": [], "enabled": False}
    dropped = run_async(run_drop_retired())
    _logger.info("vector_index.drop_retired.completed", dropped=dropped)
    return {"dropped": dropped, "enabled": True}


async def run_org_build(
    *, organization_id: UUID, generation_id: UUID, max_pages: int | None = None
) -> org_reindex_service.OrgBuildProgress:
    from app.workers.ingestion.deps import current_deps

    deps = current_deps()
    return await org_reindex_service.build_org_generation(
        organization_id=organization_id,
        generation_id=generation_id,
        qdrant_service=deps.qdrant_service,
        embedding_service=deps.embedding_service,
        usage_repository=deps.usage_repository,
        max_pages=max_pages,
    )


@celery_app.task(name=ORG_BUILD_TASK_NAME, bind=True, base=RudixTask, ignore_result=True)
def build_org_embedding_index(
    self: RudixTask, organization_id: str, generation_id: str, max_pages: int | None = None
) -> dict[str, Any]:
    pages = int(max_pages or settings.vector_index_build_max_pages_per_task)
    try:
        progress = run_async(
            run_org_build(
                organization_id=UUID(organization_id),
                generation_id=UUID(generation_id),
                max_pages=pages,
            )
        )
    except Exception as exc:
        transient = _org_build_transient(exc)
        if transient and self.request.retries < (self.max_retries or 0):
            raise TransientTaskError("organization embedding build failed, retrying") from exc
        code = (
            "build_incomplete"
            if isinstance(exc, org_reindex_service.OrgIndexBuildError)
            else "embedding_failed"
        )
        _fail_org_build(organization_id, generation_id, code, exc)
        raise PermanentTaskError(code) from exc
    if not progress.finished:
        build_org_embedding_index.apply_async(
            kwargs={
                "organization_id": organization_id,
                "generation_id": generation_id,
                "max_pages": pages,
            }
        )
    elif progress.activated:
        # First run once every process's state cache has expired: it re-embeds documents a
        # stale ingestion worker wrote only to the left index, then waits for the grace.
        purge_org_embedding_index.apply_async(
            kwargs={"organization_id": organization_id},
            countdown=math.ceil(settings.vector_index_registry_cache_seconds) + 1,
        )
    return progress.as_dict()


def _fail_org_build(organization_id: str, generation_id: str, code: str, exc: Exception) -> None:
    """Mark the generation failed and schedule the purge of the points it wrote."""
    _logger.warning(
        "vector_index.org_build.failed",
        organization_id=organization_id,
        generation_id=generation_id,
        error_code=code,
        error_type=type(exc).__name__,
    )
    failed = run_async(
        org_reindex_service.mark_failed(
            organization_id=UUID(organization_id),
            generation_id=UUID(generation_id),
            error_code=code,
        )
    )
    if failed:
        purge_org_embedding_index.apply_async(
            kwargs={"organization_id": organization_id},
            countdown=settings.org_embedding_retire_grace_seconds + 1,
        )


@dataclass(frozen=True)
class OrgPurgeOutcome:
    purged: list[str]
    next_at: datetime | None
    # Documents still missing from the active generation when the left index was due.
    missing: int = 0
    reconciled: org_reconcile_service.ReconcileResult | None = None


async def _reconcile(organization_id: UUID) -> org_reconcile_service.ReconcileResult | None:
    """Re-embed what the active generation is missing; None when that failed (the purge then
    keeps the left index and runs again later)."""
    from app.workers.ingestion.deps import current_deps

    deps = current_deps()
    try:
        return await org_reconcile_service.reconcile_active(
            organization_id=organization_id,
            qdrant_service=deps.qdrant_service,
            embedding_service=deps.embedding_service,
            usage_repository=deps.usage_repository,
            max_pages=settings.vector_index_build_max_pages_per_task,
        )
    except Exception as exc:
        _logger.warning(
            "vector_index.org_reconcile.failed",
            organization_id=str(organization_id),
            error_type=type(exc).__name__,
            transient=_org_build_transient(exc),
        )
        return None


async def run_org_purge(*, organization_id: UUID) -> OrgPurgeOutcome:
    """Reconcile the active generation, then purge what is due."""
    from app.workers.ingestion.deps import current_deps

    reconciled = await _reconcile(organization_id)
    purged = await org_reindex_service.purge_expired(
        organization_id=organization_id, qdrant_service=current_deps().qdrant_service
    )
    next_at = await org_reindex_service.next_purge_at(organization_id)
    missing = 0
    if next_at is not None and next_at <= org_reindex_service.now_utc():
        missing = await org_reindex_service.missing_from_active(organization_id)
    return OrgPurgeOutcome(purged, next_at, missing=missing, reconciled=reconciled)


def _purge_countdown(outcome: OrgPurgeOutcome) -> int:
    assert outcome.next_at is not None
    wait = math.ceil((outcome.next_at - org_reindex_service.now_utc()).total_seconds())
    if outcome.missing:
        # Held back: soon while the reconcile still has pages to go, else after a grace
        # period (an embedding error or a document that arrived meanwhile).
        reconciled = outcome.reconciled
        progressing = reconciled is not None and not reconciled.finished
        wait = 0 if progressing else settings.org_embedding_retire_grace_seconds
    return max(0, wait) + 1


@celery_app.task(name=ORG_PURGE_TASK_NAME, bind=True, base=RudixTask, ignore_result=True)
def purge_org_embedding_index(self: RudixTask, organization_id: str) -> dict[str, Any]:
    outcome = run_async(run_org_purge(organization_id=UUID(organization_id)))
    if outcome.next_at is not None:
        purge_org_embedding_index.apply_async(
            kwargs={"organization_id": organization_id},
            countdown=_purge_countdown(outcome),
        )
    reconciled = outcome.reconciled
    return {
        "purged": len(outcome.purged),
        "rescheduled": outcome.next_at is not None,
        "reconciled": reconciled.documents_written if reconciled is not None else 0,
        "held": outcome.missing > 0,
    }
