"""Run items of the evaluation run engine v2 (R18-02): create, claim, finish, upsert results.

Every method takes the organization (the tenant of the run) and filters by it, so a call with
the wrong organization touches nothing. Claims are one conditional ``UPDATE ... WHERE
status = 'pending'``: on PostgreSQL and SQLite two workers never get the same item. The
caller owns the transaction (commit after each call).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from sqlalchemy import CursorResult, and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.evaluation import EvaluationResult, EvaluationRunItem

ERROR_WORKER_LOST = "worker_lost"
ERROR_REFERENCE_MISSING = "reference_missing"


def skipped_by_stop() -> Any:
    """Items a stop (cancel, budget, error rate) left unmeasured. A ``reference_missing``
    skip is a result of its own and is not one of them."""
    return and_(
        EvaluationRunItem.status == ItemStatus.skipped.value,
        or_(
            EvaluationRunItem.error_code.is_(None),
            EvaluationRunItem.error_code != ERROR_REFERENCE_MISSING,
        ),
    )


def retryable() -> Any:
    return or_(EvaluationRunItem.status == ItemStatus.errored.value, skipped_by_stop())


@dataclass(frozen=True)
class ItemSpec:
    """One item to create: a question for one target and trial."""

    question_id: UUID
    question_hash: str
    target_index: int
    trial: int = 0


@dataclass
class ClaimedItem:
    """``attempt`` is the claim token; a delivery that bumps it keeps it up to date here."""

    id: UUID
    question_id: UUID
    question_hash: str
    target_index: int
    trial: int
    attempt: int


@dataclass(frozen=True)
class ResultPayload:
    generated_answer: str | None
    retrieval_score: float | None
    faithfulness_score: float | None
    citation_accuracy_score: float | None
    answer_relevance_score: float | None
    latency_ms: int | None
    details: dict[str, Any]
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    judge_model: str | None = None
    judge_prompt_version: str | None = None
    judge_error_code: str | None = None


class RunItemRepository:
    async def create_missing(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        specs: list[ItemSpec],
    ) -> int:
        """Insert the items whose slot does not exist yet; a replan creates nothing twice."""
        existing = {
            (row.target_index, row.evaluation_question_id, row.trial)
            for row in (
                await session.execute(
                    select(
                        EvaluationRunItem.target_index,
                        EvaluationRunItem.evaluation_question_id,
                        EvaluationRunItem.trial,
                    ).where(EvaluationRunItem.evaluation_run_id == run_id)
                )
            ).all()
        }
        base = datetime.now(UTC)
        created = 0
        for spec in specs:
            if (spec.target_index, spec.question_id, spec.trial) in existing:
                continue
            session.add(
                EvaluationRunItem(
                    organization_id=organization_id,
                    evaluation_run_id=run_id,
                    evaluation_question_id=spec.question_id,
                    target_index=spec.target_index,
                    trial=spec.trial,
                    question_hash=spec.question_hash,
                    status=ItemStatus.pending.value,
                    # Claim order follows the plan order.
                    created_at=base + timedelta(microseconds=created),
                )
            )
            created += 1
        await session.flush()
        return created

    async def claim_pending(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        target_index: int,
        limit: int,
    ) -> list[ClaimedItem]:
        """Atomically move up to ``limit`` pending items of a target to running."""
        # Two statements in the caller's transaction. A single ``UPDATE ... WHERE id IN
        # (SELECT ... LIMIT n FOR UPDATE SKIP LOCKED)`` lets the PostgreSQL planner run the
        # sub-select again per row and claims every pending item, so the ids are locked
        # first and the update then takes exactly those rows.
        picked = (
            await session.execute(
                select(EvaluationRunItem.id)
                .where(
                    EvaluationRunItem.evaluation_run_id == run_id,
                    EvaluationRunItem.organization_id == organization_id,
                    EvaluationRunItem.target_index == target_index,
                    EvaluationRunItem.status == ItemStatus.pending.value,
                )
                .order_by(
                    EvaluationRunItem.trial, EvaluationRunItem.created_at, EvaluationRunItem.id
                )
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
        ids = list(picked.all())
        if not ids:
            return []
        result = await session.execute(
            update(EvaluationRunItem)
            .where(
                EvaluationRunItem.id.in_(ids),
                EvaluationRunItem.organization_id == organization_id,
                EvaluationRunItem.status == ItemStatus.pending.value,
            )
            .values(
                status=ItemStatus.running.value,
                attempt=EvaluationRunItem.attempt + 1,
                started_at=datetime.now(UTC),
                completed_at=None,
                error_code=None,
            )
            .returning(
                EvaluationRunItem.id,
                EvaluationRunItem.evaluation_question_id,
                EvaluationRunItem.question_hash,
                EvaluationRunItem.target_index,
                EvaluationRunItem.trial,
                EvaluationRunItem.attempt,
            )
            .execution_options(synchronize_session=False)
        )
        rows = result.all()
        claimed = [
            ClaimedItem(
                id=row.id,
                question_id=row.evaluation_question_id,
                question_hash=row.question_hash,
                target_index=row.target_index,
                trial=row.trial,
                attempt=row.attempt,
            )
            for row in rows
        ]
        # RETURNING has no order: keep the plan order the ids were picked in (R18-03: a
        # sequential scripted run, and trial 0 before trial 1, rely on it).
        position = {item_id: index for index, item_id in enumerate(ids)}
        claimed.sort(key=lambda item: position[item.id])
        return claimed

    async def bump_attempt(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        item_id: UUID,
        attempt: int,
    ) -> int | None:
        """Count one more attempt of a running item (an inline retry). None when the item is
        no longer running at ``attempt``: another worker owns it now."""
        result = await session.execute(
            update(EvaluationRunItem)
            .where(
                EvaluationRunItem.id == item_id,
                EvaluationRunItem.organization_id == organization_id,
                EvaluationRunItem.status == ItemStatus.running.value,
                EvaluationRunItem.attempt == attempt,
            )
            .values(attempt=EvaluationRunItem.attempt + 1)
            .returning(EvaluationRunItem.attempt)
            .execution_options(synchronize_session=False)
        )
        row = result.first()
        return int(row.attempt) if row is not None else None

    async def finish(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        item_id: UUID,
        attempt: int,
        status: ItemStatus,
        error_code: str | None = None,
        duration_ms: int | None = None,
    ) -> bool:
        """Running to scored or errored, only for the claim that still owns the item
        (``attempt`` is the claim token). False when it was released and claimed again."""
        result = await session.execute(
            update(EvaluationRunItem)
            .where(
                EvaluationRunItem.id == item_id,
                EvaluationRunItem.organization_id == organization_id,
                EvaluationRunItem.status == ItemStatus.running.value,
                EvaluationRunItem.attempt == attempt,
            )
            .values(
                status=status.value,
                error_code=error_code,
                completed_at=datetime.now(UTC),
                duration_ms=duration_ms,
            )
            .execution_options(synchronize_session=False)
        )
        return _rowcount(result) == 1

    async def requeue(
        self, session: AsyncSession, *, organization_id: UUID, claims: list[tuple[UUID, int]]
    ) -> int:
        """Running items back to pending (a worker stops before it ran them). Each claim is
        ``(item id, attempt token)``: an item another delivery has taken since matches nothing."""
        if not claims:
            return 0
        result = await session.execute(
            update(EvaluationRunItem)
            .where(
                or_(
                    *(
                        and_(EvaluationRunItem.id == item_id, EvaluationRunItem.attempt == token)
                        for item_id, token in claims
                    )
                ),
                EvaluationRunItem.organization_id == organization_id,
                EvaluationRunItem.status == ItemStatus.running.value,
            )
            .values(status=ItemStatus.pending.value)
            .execution_options(synchronize_session=False)
        )
        return _rowcount(result)

    async def count_retryable(
        self, session: AsyncSession, *, organization_id: UUID, run_id: UUID
    ) -> int:
        result = await session.execute(
            select(func.count())
            .select_from(EvaluationRunItem)
            .where(
                EvaluationRunItem.evaluation_run_id == run_id,
                EvaluationRunItem.organization_id == organization_id,
                retryable(),
            )
        )
        return int(result.scalar_one())

    async def skip_pending(
        self, session: AsyncSession, *, organization_id: UUID, run_id: UUID
    ) -> int:
        result = await session.execute(
            update(EvaluationRunItem)
            .where(
                EvaluationRunItem.evaluation_run_id == run_id,
                EvaluationRunItem.organization_id == organization_id,
                EvaluationRunItem.status == ItemStatus.pending.value,
            )
            .values(status=ItemStatus.skipped.value, completed_at=datetime.now(UTC))
            .execution_options(synchronize_session=False)
        )
        return _rowcount(result)

    async def release_running(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        max_attempts: int,
    ) -> tuple[int, int]:
        """Items left running by a dead worker: back to pending, or errored when out of
        attempts. Returns ``(requeued, lost)``. Only call it when no worker holds the run."""
        base = (
            EvaluationRunItem.evaluation_run_id == run_id,
            EvaluationRunItem.organization_id == organization_id,
            EvaluationRunItem.status == ItemStatus.running.value,
        )
        lost = await session.execute(
            update(EvaluationRunItem)
            .where(*base, EvaluationRunItem.attempt >= max_attempts)
            .values(
                status=ItemStatus.errored.value,
                error_code=ERROR_WORKER_LOST,
                completed_at=datetime.now(UTC),
            )
            .execution_options(synchronize_session=False)
        )
        requeued = await session.execute(
            update(EvaluationRunItem)
            .where(*base)
            .values(status=ItemStatus.pending.value)
            .execution_options(synchronize_session=False)
        )
        return _rowcount(requeued), _rowcount(lost)

    async def status_counts(
        self, session: AsyncSession, *, organization_id: UUID, run_id: UUID
    ) -> dict[str, int]:
        rows = (
            await session.execute(
                select(EvaluationRunItem.status, func.count(EvaluationRunItem.id))
                .where(
                    EvaluationRunItem.evaluation_run_id == run_id,
                    EvaluationRunItem.organization_id == organization_id,
                )
                .group_by(EvaluationRunItem.status)
            )
        ).all()
        return {str(status): int(count) for status, count in rows}

    async def target_counts(
        self, session: AsyncSession, *, organization_id: UUID, run_id: UUID
    ) -> list[tuple[int, str, int]]:
        """``(target index, status, items)`` of one run."""
        rows = await session.execute(
            select(
                EvaluationRunItem.target_index,
                EvaluationRunItem.status,
                func.count(EvaluationRunItem.id),
            )
            .where(
                EvaluationRunItem.evaluation_run_id == run_id,
                EvaluationRunItem.organization_id == organization_id,
            )
            .group_by(EvaluationRunItem.target_index, EvaluationRunItem.status)
            .order_by(EvaluationRunItem.target_index)
        )
        return [(int(target), str(status), int(count)) for target, status, count in rows.all()]

    async def pending_targets(
        self, session: AsyncSession, *, organization_id: UUID, run_id: UUID
    ) -> list[int]:
        rows = (
            await session.execute(
                select(EvaluationRunItem.target_index)
                .where(
                    EvaluationRunItem.evaluation_run_id == run_id,
                    EvaluationRunItem.organization_id == organization_id,
                    EvaluationRunItem.status == ItemStatus.pending.value,
                )
                .distinct()
                .order_by(EvaluationRunItem.target_index)
            )
        ).all()
        return [int(row[0]) for row in rows]

    async def usage_totals(
        self, session: AsyncSession, *, organization_id: UUID, run_id: UUID
    ) -> tuple[int, int, Decimal]:
        """Input tokens, output tokens, cost written so far by this run's results."""
        row = (
            await session.execute(
                select(
                    func.coalesce(func.sum(EvaluationResult.input_tokens), 0),
                    func.coalesce(func.sum(EvaluationResult.output_tokens), 0),
                    func.coalesce(func.sum(EvaluationResult.cost_usd), 0),
                ).where(
                    EvaluationResult.evaluation_run_id == run_id,
                    EvaluationResult.organization_id == organization_id,
                )
            )
        ).one()
        return int(row[0]), int(row[1]), Decimal(str(row[2]))

    async def list_for_summary(
        self, session: AsyncSession, *, organization_id: UUID, run_id: UUID
    ) -> list[tuple[int, UUID, str, dict[str, Any] | None]]:
        """``(target_index, question_id, item status, result details)`` of every item."""
        rows = (
            await session.execute(
                select(
                    EvaluationRunItem.target_index,
                    EvaluationRunItem.evaluation_question_id,
                    EvaluationRunItem.status,
                    EvaluationResult.details,
                )
                .outerjoin(EvaluationResult, EvaluationResult.run_item_id == EvaluationRunItem.id)
                .where(
                    EvaluationRunItem.evaluation_run_id == run_id,
                    EvaluationRunItem.organization_id == organization_id,
                )
                .order_by(EvaluationRunItem.target_index, EvaluationRunItem.created_at)
            )
        ).all()
        return [(int(r[0]), r[1], str(r[2]), r[3]) for r in rows]

    async def upsert_result(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        item: ClaimedItem,
        payload: ResultPayload,
    ) -> None:
        """Write the result of an item; a second write for the same item updates the row."""
        for _ in range(2):
            existing = (
                await session.execute(
                    select(EvaluationResult).where(
                        EvaluationResult.run_item_id == item.id,
                        EvaluationResult.organization_id == organization_id,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                _apply(existing, payload)
                await session.flush()
                return
            row = EvaluationResult(
                organization_id=organization_id,
                evaluation_run_id=run_id,
                evaluation_question_id=item.question_id,
                run_item_id=item.id,
                target_index=item.target_index,
                trial=item.trial,
            )
            _apply(row, payload)
            try:
                async with session.begin_nested():
                    session.add(row)
                    await session.flush()
            except IntegrityError:
                continue
            return
        raise RuntimeError("evaluation result upsert did not settle")


def _apply(row: EvaluationResult, payload: ResultPayload) -> None:
    row.generated_answer = payload.generated_answer
    row.retrieval_score = payload.retrieval_score
    row.faithfulness_score = payload.faithfulness_score
    row.citation_accuracy_score = payload.citation_accuracy_score
    row.answer_relevance_score = payload.answer_relevance_score
    row.latency_ms = payload.latency_ms
    row.details = payload.details
    row.input_tokens = payload.input_tokens
    row.output_tokens = payload.output_tokens
    row.judge_model = payload.judge_model
    row.judge_prompt_version = payload.judge_prompt_version
    row.judge_error_code = payload.judge_error_code
    row.cost_usd = Decimal(str(payload.cost_usd)) if payload.cost_usd is not None else None


def _rowcount(result: Any) -> int:
    return int(cast(CursorResult[Any], result).rowcount or 0)
