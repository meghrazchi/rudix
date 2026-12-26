"""Judge tables of the evaluation run engine (1.8.0, R18-06).

- ``evaluation_judge_cache``: one judged metric of one item, keyed by a digest of rubric
  version, judge model, question, answer and context (organization scoped).
- ``evaluation_calibration_examples``: the labelled calibration set of an organization.
- ``evaluation_judge_calibrations``: agreement of a judge configuration with that set.
- ``evaluation_item_reviews``: a reviewer's override of one metric of one run item, stored
  beside the judge score (the judge score is never overwritten).
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin


def _org_column() -> Mapped[UUID]:
    return mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )


class EvaluationJudgeCache(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A cached judge verdict. Derived data: dropped by retention, never exported."""

    __tablename__ = "evaluation_judge_cache"
    __table_args__ = (
        UniqueConstraint("organization_id", "cache_digest", name="uq_evaluation_judge_cache_key"),
        Index("idx_evaluation_judge_cache_created", "created_at"),
    )

    organization_id: Mapped[UUID] = _org_column()
    cache_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    metric: Mapped[str] = mapped_column(String(32), nullable=False)
    rubric_version: Mapped[str] = mapped_column(String(32), nullable=False)
    judge_model: Mapped[str] = mapped_column(String(128), nullable=False)
    verdict: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class EvaluationCalibrationExample(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One answer with human scores per metric (D19)."""

    __tablename__ = "evaluation_calibration_examples"
    __table_args__ = (
        Index("idx_evaluation_calibration_examples_org", "organization_id"),
        Index("idx_evaluation_calibration_examples_created_by", "created_by_id"),
    )

    organization_id: Mapped[UUID] = _org_column()
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    expected_answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    context: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    human_scores: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class EvaluationJudgeCalibration(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The latest agreement of a judge configuration with the organization's labels."""

    __tablename__ = "evaluation_judge_calibrations"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "config_digest", name="uq_evaluation_judge_calibrations_config"
        ),
    )

    organization_id: Mapped[UUID] = _org_column()
    config_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    judge_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    judge_model: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    example_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    agreement: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EvaluationItemReview(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A reviewer's override of one metric of one run item (R18-06)."""

    __tablename__ = "evaluation_item_reviews"
    __table_args__ = (
        UniqueConstraint("run_item_id", "metric", name="uq_evaluation_item_reviews_item_metric"),
        CheckConstraint(
            "override_score >= 0 AND override_score <= 1",
            name="evaluation_item_reviews_score_range",
        ),
        Index("idx_evaluation_item_reviews_run", "evaluation_run_id"),
        Index("idx_evaluation_item_reviews_org", "organization_id"),
        Index("idx_evaluation_item_reviews_reviewer", "reviewer_id"),
    )

    organization_id: Mapped[UUID] = _org_column()
    evaluation_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("evaluation_runs.id", ondelete="CASCADE"), nullable=False
    )
    run_item_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_run_items.id", ondelete="CASCADE"),
        nullable=False,
    )
    metric: Mapped[str] = mapped_column(String(32), nullable=False)
    judge_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    override_score: Mapped[float] = mapped_column(Float, nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    reviewer_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
