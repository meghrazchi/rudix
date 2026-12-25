"""Judge cache, calibration set, calibrations and item reviews (R18-06).

Every method takes the organization and filters by it. The caller owns the transaction.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.evaluations.judge.service import CacheWrite
from app.models.evaluation_judge import (
    EvaluationCalibrationExample,
    EvaluationItemReview,
    EvaluationJudgeCache,
    EvaluationJudgeCalibration,
)


class JudgeRepository:
    async def cached(
        self, session: AsyncSession, *, organization_id: UUID, digests: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        if not digests:
            return {}
        rows = await session.execute(
            select(EvaluationJudgeCache.cache_digest, EvaluationJudgeCache.verdict).where(
                EvaluationJudgeCache.organization_id == organization_id,
                EvaluationJudgeCache.cache_digest.in_(list(digests)),
            )
        )
        return {str(digest): dict(verdict) for digest, verdict in rows.all()}

    async def put_cached(
        self, session: AsyncSession, *, organization_id: UUID, writes: Sequence[CacheWrite]
    ) -> list[CacheWrite]:
        """Insert the verdicts that are not there yet; returns the ones this call inserted."""
        inserted: list[CacheWrite] = []
        for write in writes:
            try:
                async with session.begin_nested():
                    session.add(
                        EvaluationJudgeCache(
                            organization_id=organization_id,
                            cache_digest=write.digest,
                            metric=write.metric,
                            rubric_version=write.rubric_version,
                            judge_model=write.judge_model,
                            verdict=write.verdict,
                        )
                    )
                    await session.flush()
            except IntegrityError:
                continue
            inserted.append(write)
        return inserted

    async def prune_cache(self, session: AsyncSession, *, before: datetime, limit: int) -> int:
        """Delete up to ``limit`` verdicts older than ``before`` (all organizations: only for
        a maintenance session)."""
        ids = (
            await session.execute(
                select(EvaluationJudgeCache.id)
                .where(EvaluationJudgeCache.created_at < before)
                .order_by(EvaluationJudgeCache.created_at)
                .limit(limit)
            )
        ).scalars()
        batch = list(ids.all())
        if batch:
            await session.execute(
                delete(EvaluationJudgeCache).where(EvaluationJudgeCache.id.in_(batch))
            )
        return len(batch)

    # -- calibration set -----------------------------------------------------------------

    async def count_examples(self, session: AsyncSession, *, organization_id: UUID) -> int:
        statement = select(func.count(EvaluationCalibrationExample.id)).where(
            EvaluationCalibrationExample.organization_id == organization_id
        )
        return int((await session.execute(statement)).scalar_one())

    async def list_examples(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        limit: int,
        after_id: UUID | None = None,
    ) -> list[EvaluationCalibrationExample]:
        """Keyset page ordered by id."""
        statement = select(EvaluationCalibrationExample).where(
            EvaluationCalibrationExample.organization_id == organization_id
        )
        if after_id is not None:
            statement = statement.where(EvaluationCalibrationExample.id > after_id)
        rows = await session.execute(
            statement.order_by(EvaluationCalibrationExample.id).limit(limit)
        )
        return list(rows.scalars().all())

    async def get_example(
        self, session: AsyncSession, *, organization_id: UUID, example_id: UUID
    ) -> EvaluationCalibrationExample | None:
        statement = select(EvaluationCalibrationExample).where(
            EvaluationCalibrationExample.organization_id == organization_id,
            EvaluationCalibrationExample.id == example_id,
        )
        return (await session.execute(statement)).scalar_one_or_none()

    async def label_versions(
        self, session: AsyncSession, *, organization_id: UUID, limit: int
    ) -> list[tuple[str, str]]:
        rows = await session.execute(
            select(EvaluationCalibrationExample.id, EvaluationCalibrationExample.updated_at)
            .where(EvaluationCalibrationExample.organization_id == organization_id)
            .order_by(EvaluationCalibrationExample.id)
            .limit(limit)
        )
        return [(str(row[0]), row[1].isoformat()) for row in rows.all()]

    async def get_calibration(
        self, session: AsyncSession, *, organization_id: UUID, config_digest: str
    ) -> EvaluationJudgeCalibration | None:
        statement = select(EvaluationJudgeCalibration).where(
            EvaluationJudgeCalibration.organization_id == organization_id,
            EvaluationJudgeCalibration.config_digest == config_digest,
        )
        return (await session.execute(statement)).scalar_one_or_none()

    async def save_calibration(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        config_digest: str,
        judge_provider: str,
        judge_model: str,
        prompt_version: str,
        example_count: int,
        agreement: dict[str, Any],
    ) -> None:
        values: dict[str, Any] = {
            "judge_provider": judge_provider,
            "judge_model": judge_model,
            "prompt_version": prompt_version,
            "example_count": example_count,
            "agreement": agreement,
            "computed_at": datetime.now(UTC),
        }
        row = await self.get_calibration(
            session, organization_id=organization_id, config_digest=config_digest
        )
        if row is None:
            try:
                async with session.begin_nested():
                    session.add(
                        EvaluationJudgeCalibration(
                            organization_id=organization_id,
                            config_digest=config_digest,
                            **values,
                        )
                    )
                    await session.flush()
                return
            except IntegrityError:
                # Another delivery wrote the first row in between.
                row = await self.get_calibration(
                    session, organization_id=organization_id, config_digest=config_digest
                )
                if row is None:
                    raise
        for name, value in values.items():
            setattr(row, name, value)
        await session.flush()

    # -- item reviews --------------------------------------------------------------------

    async def upsert_review(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        item_id: UUID,
        metric: str,
        judge_score: float | None,
        override_score: float,
        reason: str,
        reviewer_id: UUID | None,
    ) -> EvaluationItemReview:
        statement = select(EvaluationItemReview).where(
            EvaluationItemReview.organization_id == organization_id,
            EvaluationItemReview.run_item_id == item_id,
            EvaluationItemReview.metric == metric,
        )
        row = (await session.execute(statement)).scalar_one_or_none()
        if row is None:
            row = EvaluationItemReview(
                organization_id=organization_id,
                evaluation_run_id=run_id,
                run_item_id=item_id,
                metric=metric,
                judge_score=judge_score,
            )
            session.add(row)
        row.override_score = override_score
        row.reason = reason
        row.reviewer_id = reviewer_id
        await session.flush()
        return row

    async def list_reviews(
        self, session: AsyncSession, *, organization_id: UUID, run_id: UUID
    ) -> list[EvaluationItemReview]:
        """All reviews of a run (bounded by the run's item limit times three metrics)."""
        rows = await session.execute(
            select(EvaluationItemReview).where(
                EvaluationItemReview.organization_id == organization_id,
                EvaluationItemReview.evaluation_run_id == run_id,
            )
        )
        return list(rows.scalars().all())
