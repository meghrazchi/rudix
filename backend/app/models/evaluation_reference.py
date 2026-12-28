"""The reference run of an evaluation dataset (1.8.0, R18-07)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import ForeignKey, Index, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class EvaluationReferenceRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The run new runs of a dataset are compared with."""

    __tablename__ = "evaluation_reference_runs"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "evaluation_set_id", name="uq_evaluation_reference_runs_set"
        ),
        Index("idx_evaluation_reference_runs_run", "run_id"),
        Index("idx_evaluation_reference_runs_set", "evaluation_set_id"),
        Index("idx_evaluation_reference_runs_pinned_by", "pinned_by_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    evaluation_set_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("evaluation_sets.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("evaluation_runs.id", ondelete="CASCADE"), nullable=False
    )
    pinned_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
