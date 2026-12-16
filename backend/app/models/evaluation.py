from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    EvaluationDatasetStatus,
    EvaluationRunItemStatus,
    EvaluationRunStatus,
    EvaluationRunTrigger,
)


class EvaluationSet(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "evaluation_sets"
    __table_args__ = (Index("idx_evaluation_sets_organization_id", "organization_id"),)

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text(), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=EvaluationDatasetStatus.draft.value,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    owner_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    scope_json: Mapped[dict] = mapped_column("scope", JSON, nullable=False, default=dict)

    organization = relationship("Organization", back_populates="evaluation_sets")
    owner = relationship("User", foreign_keys=[owner_id])
    questions = relationship(
        "EvaluationQuestion", back_populates="evaluation_set", cascade="all, delete-orphan"
    )
    runs = relationship(
        "EvaluationRun", back_populates="evaluation_set", cascade="all, delete-orphan"
    )
    versions = relationship(
        "EvaluationDatasetVersion",
        back_populates="evaluation_set",
        cascade="all, delete-orphan",
        order_by="EvaluationDatasetVersion.version_number",
    )


class EvaluationQuestion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "evaluation_questions"
    __table_args__ = (
        CheckConstraint(
            "expected_behavior IS NULL OR expected_behavior IN ('answer', 'refuse', 'clarify')",
            name="expected_behavior_allowed",
        ),
        CheckConstraint("split IS NULL OR split IN ('dev', 'test')", name="split_allowed"),
        CheckConstraint("weight IS NULL OR weight > 0", name="weight_positive"),
        Index("idx_evaluation_questions_set_id", "evaluation_set_id"),
    )

    evaluation_set_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_sets.id", ondelete="CASCADE"),
        nullable=False,
    )
    question: Mapped[str] = mapped_column(Text(), nullable=False)
    expected_answer: Mapped[str | None] = mapped_column(Text(), nullable=True)
    expected_document_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    expected_page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    difficulty: Mapped[str | None] = mapped_column(String(16), nullable=True)
    owner_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, nullable=False, default=dict)
    question_language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    expected_answer_language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    source_language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    translation_notes: Mapped[str | None] = mapped_column(Text(), nullable=True)
    # 1.8.0 (R18-04): additive dataset rules. ``expected_sources`` is a list of
    # ``{document_id, page_number, chunk_id, document_version_id}`` and keeps the document id
    # after ``expected_document_id`` was set to NULL by a document delete. NULL fields read
    # as the legacy behaviour (see ``app.domains.evaluations.question_rules``).
    expected_sources: Mapped[list | None] = mapped_column(JSON, nullable=True)
    expected_behavior: Mapped[str | None] = mapped_column(String(16), nullable=True)
    required_facts: Mapped[list | None] = mapped_column(JSON, nullable=True)
    forbidden_content: Mapped[list | None] = mapped_column(JSON, nullable=True)
    weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    split: Mapped[str | None] = mapped_column(String(8), nullable=True)

    evaluation_set = relationship("EvaluationSet", back_populates="questions")
    expected_document = relationship("Document", back_populates="evaluation_questions")
    owner = relationship("User", foreign_keys=[owner_id])
    results = relationship("EvaluationResult", back_populates="evaluation_question")


class EvaluationDatasetVersion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "evaluation_dataset_versions"
    __table_args__ = (
        UniqueConstraint(
            "evaluation_set_id",
            "version_number",
            name="uq_evaluation_dataset_versions_set_version",
        ),
        Index("idx_eval_dataset_versions_set_id", "evaluation_set_id"),
    )

    evaluation_set_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_sets.id", ondelete="CASCADE"),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    question_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    published_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    snapshot: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    evaluation_set = relationship("EvaluationSet", back_populates="versions")
    published_by = relationship("User", foreign_keys=[published_by_id])


class EvaluationRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "evaluation_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelling', 'cancelled')",
            name="evaluation_runs_status_allowed",
        ),
        CheckConstraint(
            "outcome IS NULL OR outcome IN ('passed', 'completed_with_errors', 'failed', "
            "'cancelled', 'budget_exceeded')",
            name="evaluation_runs_outcome_allowed",
        ),
        CheckConstraint(
            "triggered_by IN ('user', 'service_account', 'schedule', 'ci')",
            name="evaluation_runs_triggered_by_allowed",
        ),
        CheckConstraint(
            "items_total >= 0 AND items_done >= 0 AND items_errored >= 0",
            name="evaluation_runs_counters_non_negative",
        ),
        UniqueConstraint(
            "organization_id", "idempotency_key", name="uq_evaluation_runs_org_idempotency_key"
        ),
        Index("idx_eval_runs_set", "evaluation_set_id", "created_at"),
        Index("idx_eval_runs_org", "organization_id", "created_at"),
        Index("idx_evaluation_runs_dataset_version", "dataset_version_id"),
        Index("idx_evaluation_runs_parent", "parent_run_id"),
        Index("idx_evaluation_runs_prompt_template_version", "prompt_template_version_id"),
        Index("idx_evaluation_runs_provider_profile", "provider_profile"),
    )

    evaluation_set_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_sets.id", ondelete="CASCADE"),
        nullable=False,
    )
    # 1.8.0 (R18-01): NULL only until the backfill finishes (expand step); the NOT NULL and the
    # removal of the dataset join come with a later release.
    organization_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=EvaluationRunStatus.queued.value
    )
    config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    prompt_template_version_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("prompt_template_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    # timestamptz in the database since the table was created; the mapping must say so, or
    # asyncpg rejects an aware datetime (R18-02).
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    model_profile_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider_profile: Mapped[str | None] = mapped_column(String(32), nullable=True)

    # 1.8.0 (R18-01): run data model. Everything below is additive and nullable or defaulted.
    dataset_version_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "evaluation_dataset_versions.id",
            ondelete="SET NULL",
            name="fk_evaluation_runs_dataset_version_id_eval_dataset_versions",
        ),
        nullable=True,
    )
    executor: Mapped[str | None] = mapped_column(String(64), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Also mirrored at ``config["metrics_summary"]`` for one release (readers still use it).
    summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    items_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    items_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    items_errored: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    total_input_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    total_output_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    total_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    triggered_by: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=EvaluationRunTrigger.user.value,
        server_default=EvaluationRunTrigger.user.value,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    config_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fingerprint: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    parent_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_runs.id", ondelete="SET NULL"),
        nullable=True,
    )

    evaluation_set = relationship("EvaluationSet", back_populates="runs")
    prompt_template_version = relationship(
        "PromptTemplateVersion", back_populates="evaluation_runs"
    )
    results = relationship(
        "EvaluationResult", back_populates="evaluation_run", cascade="all, delete-orphan"
    )
    items = relationship(
        "EvaluationRunItem", back_populates="evaluation_run", cascade="all, delete-orphan"
    )
    pipeline_runs = relationship("PipelineRun", back_populates="evaluation_run")


class EvaluationRunItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One unit of work of a run: a question, for one target, in one trial (R18-01)."""

    __tablename__ = "evaluation_run_items"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'scored', 'errored', 'skipped')",
            name="evaluation_run_items_status_allowed",
        ),
        CheckConstraint(
            "target_index >= 0 AND trial >= 0 AND attempt >= 0",
            name="run_items_counters_non_negative",
        ),
        UniqueConstraint(
            "evaluation_run_id",
            "target_index",
            "evaluation_question_id",
            "trial",
            name="uq_evaluation_run_items_slot",
        ),
        Index("idx_evaluation_run_items_run_status", "evaluation_run_id", "status"),
        Index("idx_evaluation_run_items_org", "organization_id"),
        Index("idx_evaluation_run_items_question", "evaluation_question_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    evaluation_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    evaluation_question_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_questions.id", ondelete="CASCADE"),
        nullable=False,
    )
    target_index: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    trial: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # SHA-256 of the question text and expectations as they were when the run started.
    question_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=EvaluationRunItemStatus.pending.value,
        server_default=EvaluationRunItemStatus.pending.value,
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    evaluation_run = relationship("EvaluationRun", back_populates="items")
    evaluation_question = relationship("EvaluationQuestion")
    result = relationship("EvaluationResult", back_populates="run_item", uselist=False)


class EvaluationResult(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "evaluation_results"
    __table_args__ = (
        UniqueConstraint("run_item_id", name="uq_evaluation_results_run_item_id"),
        Index("idx_evaluation_results_run_id", "evaluation_run_id"),
        Index("idx_evaluation_results_question", "evaluation_question_id"),
        Index("idx_evaluation_results_org", "organization_id"),
    )

    evaluation_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    evaluation_question_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_questions.id", ondelete="CASCADE"),
        nullable=False,
    )
    generated_answer: Mapped[str | None] = mapped_column(Text(), nullable=True)
    retrieval_score: Mapped[float | None] = mapped_column(nullable=True)
    faithfulness_score: Mapped[float | None] = mapped_column(nullable=True)
    citation_accuracy_score: Mapped[float | None] = mapped_column(nullable=True)
    answer_relevance_score: Mapped[float | None] = mapped_column(nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    detected_answer_language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    language_match_score: Mapped[float | None] = mapped_column(nullable=True)

    # 1.8.0 (R18-01). ``organization_id`` stays nullable until a later contract migration
    # (the table is large, so SET NOT NULL is not allowed here); the application always sets it.
    organization_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=True,
    )
    run_item_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_run_items.id", ondelete="SET NULL"),
        nullable=True,
    )
    target_index: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    trial: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    input_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    judge_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    judge_prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    judge_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)

    evaluation_run = relationship("EvaluationRun", back_populates="results")
    evaluation_question = relationship("EvaluationQuestion", back_populates="results")
    run_item = relationship("EvaluationRunItem", back_populates="result")
