"""Documents ingested around activation are not lost (1.1.0, R11-08 review).

An ingestion worker whose state cache still shows the organization's generation as
``building`` writes a document only to the platform index after the generation became
active. The purge task re-embeds it into the active generation first, and keeps the
platform points while that has not happened.
"""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any

import pytest
from ingestion_golden_support import (
    Seeded,
    ingestion_env,  # noqa: F401  (fixture)
)
from test_org_embedding_generations import (
    ORG_MODEL,
    _add_document,
    _build,
    _org_points,
    _qdrant,
    _request,
    _rows,
    _search,
    vi,  # noqa: F401  (fixture)
)
from vector_index_support import VectorIndexEnv

from app.core.config import settings
from app.domains.ai.providers.protocols import EmbeddingRequest, EmbeddingResponse
from app.domains.vector_index.services import org_index_service, org_reconcile_service
from app.domains.vector_index.services import org_reindex_service as builder
from app.workers import vector_index_tasks
from app.workers.ingestion.deps import current_deps

pytestmark = pytest.mark.isolation

LATER = timedelta(seconds=61)
OTHER_TEXT = (
    "Travel policy. Economy class is booked for flights under six hours. Hotel rooms are "
    "reimbursed up to the city rate published by finance each quarter."
)


def _activate_with_stale_worker(
    vi: VectorIndexEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    count: int = 1,
) -> tuple[Seeded, Any, list[Seeded]]:
    """Activate a generation, then ingest ``count`` documents in a process whose state cache
    still shows it building: they go only to the platform index."""
    a1 = vi.seed_indexed("a1")
    org = a1.organization_id
    row = _request(vi, a1, "gemini", ORG_MODEL)
    stale = vi.run(org_index_service.registry.state(org, force=True))
    assert stale.building is not None and stale.active is None
    assert _build(vi, a1, row).activated

    monkeypatch.setattr(settings, "vector_index_registry_cache_seconds", 3600.0)
    org_index_service.registry._entries[org] = (time.monotonic(), stale)
    late: list[Seeded] = []
    for index in range(count):
        vi.env.set_content(f"{OTHER_TEXT} Section {index}.".encode())
        late.append(_add_document(vi, a1, f"late-{index}"))
    monkeypatch.setattr(settings, "vector_index_registry_cache_seconds", 0.0)
    org_index_service.registry.invalidate()

    for document in late:
        assert vi.points(settings.qdrant_collection, document)
        assert not vi.points(row.collection_name, document)
    return a1, row, late


def _capture(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    countdowns: list[int] = []
    monkeypatch.setattr(
        vector_index_tasks.purge_org_embedding_index,
        "apply_async",
        lambda kwargs=None, countdown=0, **_: countdowns.append(countdown),
    )
    return countdowns


def _after_grace(monkeypatch: pytest.MonkeyPatch) -> None:
    later = builder.now_utc() + LATER
    monkeypatch.setattr(builder, "now_utc", lambda: later)


def test_purge_reembeds_a_document_a_stale_worker_wrote_to_the_platform(
    vi: VectorIndexEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a1, row, (late,) = _activate_with_stale_worker(vi, monkeypatch)
    org = a1.organization_id
    countdowns = _capture(monkeypatch)
    _after_grace(monkeypatch)

    outcome = vector_index_tasks.purge_org_embedding_index.run(organization_id=str(org))

    assert outcome == {"purged": 1, "rescheduled": False, "reconciled": 1, "held": False}
    assert countdowns == []
    # The platform points are gone, the document lives on in the organization's index.
    assert not _org_points(vi, settings.qdrant_collection, org)
    assert len(vi.points(row.collection_name, late)) == vi.chunk_count(late)
    assert late.document_id in {c.document_id for c in _search(vi, org)}
    reasons = [(e.metadata_json or {}).get("reason") for e in vi.usage_events()]
    assert reasons.count(org_reconcile_service.USAGE_REASON) == 1

    # Idempotent: nothing is missing any more.
    again = vi.run(
        org_reconcile_service.reconcile_active(
            organization_id=org,
            qdrant_service=_qdrant(),
            embedding_service=current_deps().embedding_service,
            usage_repository=current_deps().usage_repository,
        )
    )
    assert again.documents_written == 0 and again.finished


def test_purge_keeps_the_platform_points_while_a_document_is_missing(
    vi: VectorIndexEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a1, row, (late,) = _activate_with_stale_worker(vi, monkeypatch)
    org = a1.organization_id
    countdowns = _capture(monkeypatch)
    original = vi.provider.embed

    async def broken(request: EmbeddingRequest) -> EmbeddingResponse:
        if request.model == ORG_MODEL:
            raise ValueError("provider rejected the request")
        return await original(request)

    monkeypatch.setattr(vi.provider, "embed", broken)
    _after_grace(monkeypatch)

    held = vector_index_tasks.purge_org_embedding_index.run(organization_id=str(org))
    assert held == {"purged": 0, "rescheduled": True, "reconciled": 0, "held": True}
    assert countdowns == [settings.org_embedding_retire_grace_seconds + 1]
    assert vi.points(settings.qdrant_collection, late)
    assert _rows(vi, org)[1].platform_purge_after is not None
    # The purge at the start of a build holds back too.
    assert vi.run(builder.purge_expired(organization_id=org, qdrant_service=_qdrant())) == []

    monkeypatch.setattr(vi.provider, "embed", original)
    done = vector_index_tasks.purge_org_embedding_index.run(organization_id=str(org))
    assert done == {"purged": 1, "rescheduled": False, "reconciled": 1, "held": False}
    assert len(vi.points(row.collection_name, late)) == vi.chunk_count(late)
    assert late.document_id in {c.document_id for c in _search(vi, org)}


def test_a_reconcile_with_pages_to_go_reschedules_the_purge_soon(
    vi: VectorIndexEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a1, _, late = _activate_with_stale_worker(vi, monkeypatch, count=2)
    org = str(a1.organization_id)
    countdowns = _capture(monkeypatch)
    monkeypatch.setattr(settings, "vector_index_build_batch_documents", 1)
    monkeypatch.setattr(settings, "vector_index_build_max_pages_per_task", 1)
    _after_grace(monkeypatch)

    first = vector_index_tasks.purge_org_embedding_index.run(organization_id=org)
    assert first == {"purged": 0, "rescheduled": True, "reconciled": 1, "held": True}
    assert countdowns == [1]
    second = vector_index_tasks.purge_org_embedding_index.run(organization_id=org)
    assert second == {"purged": 1, "rescheduled": False, "reconciled": 1, "held": False}
    assert {d.document_id for d in late} <= {c.document_id for c in _search(vi, a1.organization_id)}


def test_reconcile_skips_without_an_active_generation_or_with_the_flag_off(
    vi: VectorIndexEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a1 = vi.seed_indexed("a1")
    deps = current_deps()

    def _reconcile() -> Any:
        return vi.run(
            org_reconcile_service.reconcile_active(
                organization_id=a1.organization_id,
                qdrant_service=deps.qdrant_service,
                embedding_service=deps.embedding_service,
                usage_repository=deps.usage_repository,
            )
        )

    assert _reconcile().skipped_reason == "no_active_generation"
    _request(vi, a1, "gemini", ORG_MODEL)
    assert _reconcile().skipped_reason == "no_active_generation"  # building only
    assert vi.run(builder.missing_from_active(a1.organization_id)) == 0
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", False)
    assert _reconcile().skipped_reason == "disabled"


def test_a_failing_reconcile_does_not_stop_the_purge_of_failed_builds(
    vi: VectorIndexEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a1 = vi.seed_indexed("a1")

    async def boom(**_: Any) -> Any:
        raise ConnectionError("qdrant down")

    monkeypatch.setattr(org_reconcile_service, "reconcile_active", boom)
    outcome = vector_index_tasks.purge_org_embedding_index.run(
        organization_id=str(a1.organization_id)
    )
    assert outcome == {"purged": 0, "rescheduled": False, "reconciled": 0, "held": False}
