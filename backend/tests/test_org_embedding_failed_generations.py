"""Failed organization embedding generations and late purges (1.1.0, R11-08 review).

- a second switch inside the platform grace period still purges the platform points;
- a superseded or failed build's partial points are reached by document deletes, purged
  after the grace period, and never come back when the organization switches back;
- a running build stops once superseded;
- a permanent error, or retries running out, marks the build ``failed``;
- the purge task schedules itself again while something waits for its grace period.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from ingestion_golden_support import ingestion_env  # noqa: F401  (fixture)
from sqlalchemy import select
from test_org_embedding_generations import (
    ORG_MODEL,
    SECOND_MODEL,
    _add_document,
    _build,
    _org_points,
    _qdrant,
    _request,
    _rows,
    _search,
    vi,  # noqa: F401  (fixture)
)
from vector_index_support import OLD_MODEL, VectorIndexEnv

from app.application import outbox
from app.application.admin import org_embedding
from app.core.config import settings
from app.db.tenant_context import tenant_context_scope
from app.domains.ai.providers.errors import ProviderAuthenticationError
from app.domains.vector_index.schemas.org_embedding import OrgEmbeddingChangeRequest
from app.domains.vector_index.services import org_index_service
from app.domains.vector_index.services import org_reindex_service as builder
from app.models.outbox import OutboxMessage
from app.workers import vector_index_tasks
from app.workers.base_task import PermanentTaskError, TransientTaskError

pytestmark = pytest.mark.isolation

LATER = timedelta(seconds=61)


def _purge(
    vi: VectorIndexEnv,  # noqa: F811
    org: UUID,
    *,
    after: timedelta = LATER,
) -> list[str]:
    return vi.run(  # type: ignore[no-any-return]
        builder.purge_expired(
            organization_id=org, qdrant_service=_qdrant(), now=builder.now_utc() + after
        )
    )


def test_second_switch_inside_the_platform_grace_still_purges_the_platform(
    vi: VectorIndexEnv,  # noqa: F811
) -> None:
    a1 = vi.seed_indexed("a1")
    b1 = vi.seed_indexed("b1")
    org = a1.organization_id
    platform = settings.qdrant_collection
    _build(vi, a1, _request(vi, a1, "gemini", ORG_MODEL))
    _build(vi, a1, _request(vi, a1, "openai", SECOND_MODEL))
    rows = _rows(vi, org)
    # The platform purge time stays on the row that is retired now.
    assert rows[1].state == "retired" and rows[1].platform_purge_after is not None
    assert vi.points(platform, a1)

    # Inside the grace period nothing goes; next_purge_at reports when to come back.
    assert _purge(vi, org, after=timedelta(seconds=0)) == []
    assert vi.run(builder.next_purge_at(org)) is not None

    purged = _purge(vi, org)
    assert platform in purged
    assert not _org_points(vi, platform, org)
    assert vi.points(platform, b1)  # other organizations keep theirs
    assert all(row.platform_purge_after is None for row in _rows(vi, org).values())
    assert vi.run(builder.next_purge_at(org)) is None


def test_failed_build_points_are_deleted_purged_and_never_come_back(
    vi: VectorIndexEnv,  # noqa: F811
) -> None:
    from app.workers.ingestion import deletion

    vi.env.monkeypatch.setattr(deletion, "_delete_objects_by_prefix", lambda **_: 0)
    a1 = vi.seed_indexed("a1")
    a2 = _add_document(vi, a1, "a2")
    org = a1.organization_id
    first = _request(vi, a1, "gemini", ORG_MODEL)
    assert not _build(vi, a1, first, max_pages=1).finished  # partial: points, no activation
    assert vi.points(first.collection_name, a2)

    second = _request(vi, a1, "openai", SECOND_MODEL)  # supersedes the first build
    assert not _build(vi, a1, second, max_pages=1).finished
    rows = _rows(vi, org)
    assert (rows[1].state, rows[1].error_code) == ("failed", "superseded")
    assert rows[1].retire_after is not None
    state = vi.run(org_index_service.registry.state(org, force=True))
    assert first.collection_name in state.delete_collections

    # A delete reaches the failed build's collection too.
    vi.delete(a2)
    assert not vi.points(first.collection_name, a2)

    # Switch back to the first identity: the collection is shared again.
    third = _request(vi, a1, "gemini", ORG_MODEL)
    assert third.collection_name == first.collection_name
    assert _build(vi, a1, third).activated
    assert {c.document_id for c in _search(vi, org)} == {a1.document_id}
    assert not vi.points(first.collection_name, a2)

    # After the grace period: the second build's points go, the collection in use stays.
    purged = _purge(vi, org)
    assert second.collection_name in purged and first.collection_name not in purged
    assert not _org_points(vi, second.collection_name, org)
    assert len(_org_points(vi, first.collection_name, org)) == vi.chunk_count(a1)
    rows = _rows(vi, org)
    assert (rows[1].state, rows[2].state, rows[3].state) == ("dropped", "dropped", "active")


def test_superseded_build_stops_at_its_next_page(
    vi: VectorIndexEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a1 = vi.seed_indexed("a1")
    _add_document(vi, a1, "a2")
    row = _request(vi, a1, "gemini", ORG_MODEL)
    monkeypatch.setattr(settings, "vector_index_build_batch_documents", 1)
    real = builder._refresh_progress

    async def _superseded_after_first_page(org: UUID, generation_id: UUID) -> Any:
        result = await real(org, generation_id)
        await builder.mark_failed(
            organization_id=org, generation_id=generation_id, error_code="superseded"
        )
        return result

    monkeypatch.setattr(builder, "_refresh_progress", _superseded_after_first_page)
    progress = _build(vi, a1, row)
    assert progress.skipped_reason == "not_building" and progress.documents_written == 1
    assert not progress.activated
    assert _rows(vi, a1.organization_id)[1].state == "failed"
    # A second mark is a no-op.
    assert not vi.run(
        builder.mark_failed(
            organization_id=a1.organization_id, generation_id=row.id, error_code="x"
        )
    )


def _capture(monkeypatch: pytest.MonkeyPatch) -> list[tuple[dict[str, Any], int]]:
    purges: list[tuple[dict[str, Any], int]] = []
    monkeypatch.setattr(
        vector_index_tasks.purge_org_embedding_index,
        "apply_async",
        lambda kwargs=None, countdown=0, **_: purges.append((kwargs or {}, countdown)),
    )
    return purges


@pytest.mark.parametrize(
    ("error", "retries_left", "code"),
    [
        (ProviderAuthenticationError("revoked"), True, "embedding_failed"),
        (RuntimeError("boom"), True, "embedding_failed"),
        (builder.OrgIndexBuildError("short"), False, "build_incomplete"),
        (TimeoutError("slow"), False, "embedding_failed"),
    ],
)
def test_permanent_or_exhausted_build_errors_fail_the_generation(
    vi: VectorIndexEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    retries_left: bool,
    code: str,
) -> None:
    a1 = vi.seed_indexed("a1")
    org = a1.organization_id
    row = _request(vi, a1, "gemini", ORG_MODEL)
    purges = _capture(monkeypatch)
    task = vector_index_tasks.build_org_embedding_index
    if not retries_left:
        monkeypatch.setattr(task, "max_retries", 0)

    async def _raise(**_: Any) -> Any:
        raise error

    monkeypatch.setattr(builder, "_build_document", _raise)
    kwargs = {"organization_id": str(org), "generation_id": str(row.id)}
    with pytest.raises(PermanentTaskError) as caught:
        task.run(**kwargs)
    assert str(caught.value) == code
    failed = _rows(vi, org)[1]
    assert (failed.state, failed.error_code) == ("failed", code)
    assert purges == [({"organization_id": str(org)}, 61)]
    # GET /embedding no longer shows a build that never ends.
    assert vi.run(org_index_service.registry.state(org, force=True)).building is None

    # A redelivery for the failed generation does not mark or schedule anything again.
    monkeypatch.setattr(builder, "purge_expired", _raise)
    with pytest.raises(PermanentTaskError):
        task.run(**kwargs)
    assert len(purges) == 1


def test_transient_build_errors_retry_while_retries_remain(
    vi: VectorIndexEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a1 = vi.seed_indexed("a1")
    row = _request(vi, a1, "gemini", ORG_MODEL)

    async def _raise(**_: Any) -> Any:
        raise ConnectionError("reset")

    monkeypatch.setattr(builder, "_build_document", _raise)
    with pytest.raises(TransientTaskError):
        vector_index_tasks.build_org_embedding_index.run(
            organization_id=str(a1.organization_id), generation_id=str(row.id)
        )
    assert _rows(vi, a1.organization_id)[1].state == "building"


def test_purge_task_reschedules_until_nothing_waits(
    vi: VectorIndexEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a1 = vi.seed_indexed("a1")
    org = str(a1.organization_id)
    _build(vi, a1, _request(vi, a1, "gemini", ORG_MODEL))
    purges = _capture(monkeypatch)

    assert vector_index_tasks.purge_org_embedding_index.run(organization_id=org) == {
        "purged": 0,
        "rescheduled": True,
        "reconciled": 0,
        "held": False,
    }
    assert purges and 1 < purges[0][1] <= 62

    later = builder.now_utc() + LATER
    monkeypatch.setattr(builder, "now_utc", lambda: later)
    done = vector_index_tasks.purge_org_embedding_index.run(organization_id=org)
    assert done["purged"] >= 1 and done["rescheduled"] is False and len(purges) == 1


def test_change_that_supersedes_a_build_dispatches_a_purge(
    vi: VectorIndexEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a1 = vi.seed_indexed("a1")
    org = a1.organization_id
    platform_model = f"{OLD_MODEL}:{settings.qdrant_vector_size}"
    monkeypatch.setattr(settings, "openai_embedding_models", platform_model)
    sent: list[Any] = []
    monkeypatch.setattr(outbox, "_publish", lambda dispatch: sent.append(dispatch) or "ok")

    async def _enabled(*_: Any) -> None:
        return None

    monkeypatch.setattr(org_embedding, "_require_enabled", _enabled)

    async def _change(provider: str, model: str) -> Any:
        with tenant_context_scope(org):
            async with vi.env.factory() as session:
                return await org_embedding.change_embedding(
                    session,
                    organization_id=org,
                    actor_user_id=a1.user_id,
                    body=OrgEmbeddingChangeRequest(provider=provider, model=model),
                )

    assert vi.run(_change("gemini", ORG_MODEL)).status == "building"
    assert [d.task_name for d in sent] == [org_embedding.BUILD_TASK_NAME]
    # Back to the platform model: the build is superseded, its points need a purge.
    unchanged = vi.run(_change("openai", OLD_MODEL))
    assert unchanged.status == "unchanged"
    assert [d.task_name for d in sent[1:]] == [org_embedding.PURGE_TASK_NAME]
    assert sent[1].kwargs == {"organization_id": str(org)}

    async def _messages() -> list[str]:
        async with vi.env.factory() as session:
            rows = await session.execute(
                select(OutboxMessage.dedupe_key).where(OutboxMessage.organization_id == org)
            )
            return sorted(str(key) for key in rows.scalars())

    keys = vi.run(_messages())
    assert any(key.startswith("org-embedding-purge:") for key in keys)


def test_naive_times_from_the_database_are_read_as_utc() -> None:
    from datetime import UTC, datetime

    naive = datetime(2026, 1, 1, 12, 0)
    assert builder._aware(naive) == naive.replace(tzinfo=UTC)
    assert builder._aware(None) is None
