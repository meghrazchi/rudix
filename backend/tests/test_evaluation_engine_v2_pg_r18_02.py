"""Run engine v2 on PostgreSQL (R18-02): claims, locks, leases, timestamptz.

Selected by the ``requires_postgres`` marker (``make test-postgres``, the CI job "Backend
PostgreSQL tests"). Each test deletes the rows it creates, scoped by its own organization.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.repositories.run_control import RunControlRepository
from app.domains.evaluations.repositories.run_items import (
    ItemSpec,
    ResultPayload,
    RunItemRepository,
)
from app.domains.evaluations.repositories.run_lease import RunLeaseRepository
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.enums import EvaluationRunStatus as RunStatus
from app.models.evaluation import (
    EvaluationQuestion,
    EvaluationResult,
    EvaluationRun,
    EvaluationRunItem,
    EvaluationSet,
)
from app.models.organization import Organization

pytestmark = pytest.mark.requires_postgres
Factory = async_sessionmaker[AsyncSession]
_items = RunItemRepository()
_control = RunControlRepository()
_leases = RunLeaseRepository()


async def _seed(factory: Factory, n: int = 30, status: str = "running") -> tuple[UUID, UUID]:
    org = uuid4()
    async with factory() as s:
        s.add(Organization(id=org, name="pg", slug=f"pg-{org.hex[:10]}"))
        await s.flush()
        evaluation_set = EvaluationSet(organization_id=org, name="s")
        s.add(evaluation_set)
        await s.flush()
        questions = [
            EvaluationQuestion(evaluation_set_id=evaluation_set.id, question=f"q{i}")
            for i in range(n)
        ]
        s.add_all(questions)
        run = EvaluationRun(
            evaluation_set_id=evaluation_set.id, organization_id=org, status=status, config={}
        )
        s.add(run)
        await s.flush()
        await _items.create_missing(
            s,
            organization_id=org,
            run_id=run.id,
            specs=[ItemSpec(q.id, "h", 0) for q in questions],
        )
        await s.commit()
        return org, run.id


async def _cleanup(factory: Factory, org: UUID) -> None:
    async with factory() as s:
        sets = select(EvaluationSet.id).where(EvaluationSet.organization_id == org)
        runs = select(EvaluationRun.id).where(EvaluationRun.evaluation_set_id.in_(sets))
        await s.execute(
            delete(EvaluationResult).where(EvaluationResult.evaluation_run_id.in_(runs))
        )
        await s.execute(
            delete(EvaluationRunItem).where(EvaluationRunItem.evaluation_run_id.in_(runs))
        )
        await s.execute(delete(EvaluationRun).where(EvaluationRun.id.in_(runs)))
        await s.execute(
            delete(EvaluationQuestion).where(EvaluationQuestion.evaluation_set_id.in_(sets))
        )
        await s.execute(delete(EvaluationSet).where(EvaluationSet.organization_id == org))
        await s.execute(delete(Organization).where(Organization.id == org))
        await s.commit()


async def _parallel(
    factory: Factory, count: int, call: Callable[[AsyncSession, int], Awaitable[Any]]
) -> list[Any]:
    """Run ``call`` on ``count`` real connections at once; each commits when it is done, so
    a writer that waits on a row lock is released by the other's commit."""

    async def one(i: int) -> Any:
        async with factory() as session:
            result = await call(session, i)
            await session.commit()
            return result

    return list(await asyncio.gather(*(one(i) for i in range(count))))


async def test_claim_honours_the_limit_and_concurrent_claims_are_disjoint(
    pg_session_factory: Factory,
) -> None:
    org, run_id = await _seed(pg_session_factory)
    try:
        async with pg_session_factory() as s:
            first = await _items.claim_pending(
                s, organization_id=org, run_id=run_id, target_index=0, limit=10
            )
            await s.commit()
        assert len(first) == 10  # not all 30
        results = await _parallel(
            pg_session_factory,
            8,
            lambda s, _i: _items.claim_pending(
                s, organization_id=org, run_id=run_id, target_index=0, limit=3
            ),
        )
        ids = [item.id for batch in results for item in batch]
        assert len(ids) == len(set(ids)) == 20  # 20 were left, each claimed at most once
        assert not set(ids) & {item.id for item in first}
        async with pg_session_factory() as s:
            counts = await _items.status_counts(s, organization_id=org, run_id=run_id)
        assert counts == {"running": 30}
    finally:
        await _cleanup(pg_session_factory, org)


async def test_two_claims_in_flight_do_not_block_or_overlap(pg_session_factory: Factory) -> None:
    org, run_id = await _seed(pg_session_factory)
    a, b = pg_session_factory(), pg_session_factory()
    try:
        ca = await _items.claim_pending(
            a, organization_id=org, run_id=run_id, target_index=0, limit=10
        )
        # A holds its row locks (not committed): B must skip them, not wait.
        cb = await asyncio.wait_for(
            _items.claim_pending(b, organization_id=org, run_id=run_id, target_index=0, limit=10),
            timeout=10,
        )
        assert len(ca) == len(cb) == 10
        assert not {i.id for i in ca} & {i.id for i in cb}
        await a.commit()
        await b.commit()
    finally:
        await a.close()
        await b.close()
        await _cleanup(pg_session_factory, org)


async def test_a_stale_claim_cannot_finish_an_item_claimed_again(
    pg_session_factory: Factory,
) -> None:
    org, run_id = await _seed(pg_session_factory, n=1)
    try:
        async with pg_session_factory() as s:
            (first,) = await _items.claim_pending(
                s, organization_id=org, run_id=run_id, target_index=0, limit=1
            )
            await _items.release_running(s, organization_id=org, run_id=run_id, max_attempts=5)
            (second,) = await _items.claim_pending(
                s, organization_id=org, run_id=run_id, target_index=0, limit=1
            )
            await s.commit()
        assert (first.attempt, second.attempt) == (1, 2)
        async with pg_session_factory() as s:
            stale = await _items.finish(
                s, organization_id=org, item_id=first.id, attempt=1, status=ItemStatus.scored
            )
            fresh = await _items.finish(
                s, organization_id=org, item_id=second.id, attempt=2, status=ItemStatus.scored
            )
            await s.commit()
        assert (stale, fresh) == (False, True)
    finally:
        await _cleanup(pg_session_factory, org)


async def test_timestamps_are_written_as_timestamptz(pg_session_factory: Factory) -> None:
    org, run_id = await _seed(pg_session_factory, n=1)
    try:
        async with pg_session_factory() as s:
            moved = await EvaluationRepository().update_evaluation_run_status(
                s,
                evaluation_run_id=run_id,
                status=RunStatus.completed.value,
                mark_started=True,
                mark_completed=True,
            )
            await s.commit()
            assert moved is not None
        async with pg_session_factory() as s:
            assert await _control.transition(
                s,
                organization_id=org,
                run_id=run_id,
                from_statuses=[RunStatus.completed.value],
                to_status=RunStatus.failed,
                mark_started=True,
                mark_completed=True,
            )
            assert await _control.request_cancel(s, organization_id=org, run_id=run_id)
            await s.commit()
        async with pg_session_factory() as s:
            run = (
                await s.execute(select(EvaluationRun).where(EvaluationRun.id == run_id))
            ).scalar_one()
            assert run.started_at is not None and run.started_at.tzinfo is not None
            assert run.completed_at is not None and run.completed_at.tzinfo is not None
    finally:
        await _cleanup(pg_session_factory, org)


async def test_only_one_of_two_transitions_wins(pg_session_factory: Factory) -> None:
    org, run_id = await _seed(pg_session_factory, n=1)
    try:

        async def move(s: AsyncSession, i: int) -> bool:
            return await _control.transition(
                s,
                organization_id=org,
                run_id=run_id,
                from_statuses=[RunStatus.running.value],
                to_status=RunStatus.completed if i == 0 else RunStatus.failed,
                mark_completed=True,
            )

        results = await _parallel(pg_session_factory, 2, move)
        assert sorted(results) == [False, True]
    finally:
        await _cleanup(pg_session_factory, org)


async def test_merge_config_loses_no_key_under_concurrency(pg_session_factory: Factory) -> None:
    org, run_id = await _seed(pg_session_factory, n=1)
    try:

        async def merge(s: AsyncSession, i: int) -> None:
            await _control.merge_config(
                s,
                organization_id=org,
                run_id=run_id,
                patch={f"k{i}": i},
                state_patch={f"s{i}": i},
            )
            await s.commit()

        await _parallel(pg_session_factory, 6, merge)
        async with pg_session_factory() as s:
            run = (
                await s.execute(select(EvaluationRun).where(EvaluationRun.id == run_id))
            ).scalar_one()
            assert all(run.config[f"k{i}"] == i for i in range(6))
            assert all(run.config["engine_state"][f"s{i}"] == i for i in range(6))
    finally:
        await _cleanup(pg_session_factory, org)


async def test_only_one_delivery_gets_the_lease(pg_session_factory: Factory) -> None:
    org, run_id = await _seed(pg_session_factory, n=1)
    try:

        async def take(s: AsyncSession, i: int) -> bool:
            ok = await _leases.acquire(
                s, organization_id=org, run_id=run_id, owner=f"w{i}", ttl_seconds=60
            )
            await s.commit()
            return ok

        results = await _parallel(pg_session_factory, 5, take)
        assert results.count(True) == 1
        async with pg_session_factory() as s:
            owner = next(f"w{i}" for i, ok in enumerate(results) if ok)
            assert await _leases.release(s, organization_id=org, run_id=run_id, owner=owner)
            assert await _leases.acquire(
                s, organization_id=org, run_id=run_id, owner="late", ttl_seconds=60
            )
            await s.commit()
    finally:
        await _cleanup(pg_session_factory, org)


async def test_concurrent_result_upserts_leave_one_row(pg_session_factory: Factory) -> None:
    org, run_id = await _seed(pg_session_factory, n=1)
    try:
        async with pg_session_factory() as s:
            (item,) = await _items.claim_pending(
                s, organization_id=org, run_id=run_id, target_index=0, limit=1
            )
            await s.commit()
        payload = ResultPayload(None, 1.0, None, None, None, 1, {"x": 1})

        async def upsert(s: AsyncSession, _i: int) -> None:
            await _items.upsert_result(
                s, organization_id=org, run_id=run_id, item=item, payload=payload
            )

        await _parallel(pg_session_factory, 2, upsert)
        async with pg_session_factory() as s:
            rows = (
                await s.execute(
                    select(EvaluationResult).where(EvaluationResult.run_item_id == item.id)
                )
            ).scalars()
            assert len(list(rows.all())) == 1
    finally:
        await _cleanup(pg_session_factory, org)


async def test_a_whole_run_completes_on_postgres(
    pg_session_factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plan, claim in batches, results, finalize and the lease, end to end."""
    from app.core.config import settings
    from app.domains.chat.services.query_retrieval_service import RetrievedCandidate
    from app.workers import evaluation_tasks
    from app.workers.evaluation.engine.entry import drive
    from tests.evaluation_engine_support import ScriptedRetrieval
    from tests.evaluation_pinned_support import _publish
    from tests.test_evaluation_worker import FakeLLMService

    org, run_id = await _seed(pg_session_factory, n=5, status="queued")
    try:
        async with pg_session_factory() as s:
            await s.execute(delete(EvaluationRunItem))  # the engine plans its own items
            run = (
                await s.execute(select(EvaluationRun).where(EvaluationRun.id == run_id))
            ).scalar_one()
            run.config = {"run_engine": "v2", "rerank": False}
            # The engine only measures a published dataset version (R18-04).
            await _publish(s, run, org)
        retrieval = ScriptedRetrieval(
            RetrievedCandidate(
                document_id=uuid4(),
                chunk_id=uuid4(),
                filename="a.pdf",
                page_number=1,
                text="text",
                similarity_score=0.9,
            )
        )
        monkeypatch.setattr(evaluation_tasks, "SessionLocal", pg_session_factory)
        monkeypatch.setattr(evaluation_tasks, "LLMService", FakeLLMService)
        monkeypatch.setattr(evaluation_tasks, "_query_retrieval_service", retrieval)
        monkeypatch.setattr(settings, "evaluation_batch_size", 2)
        result = await drive(str(run_id), request_id=None, organization_id=None, user_id=None)
        assert result["status"] == "completed"
        async with pg_session_factory() as s:
            counts = await _items.status_counts(s, organization_id=org, run_id=run_id)
            results = (
                await s.execute(
                    select(EvaluationResult).where(EvaluationResult.evaluation_run_id == run_id)
                )
            ).scalars()
            run = (
                await s.execute(select(EvaluationRun).where(EvaluationRun.id == run_id))
            ).scalar_one()
            assert counts == {"scored": 5}
            assert len(list(results.all())) == 5
            assert run.completed_at is not None and run.items_done == 5
            assert "lease" not in run.config["engine_state"]
    finally:
        await _cleanup(pg_session_factory, org)
