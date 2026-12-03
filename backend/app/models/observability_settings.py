from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin

LANGFUSE_REDACTION_MODES: tuple[str, ...] = ("none", "inputs", "all")


class OrgObservabilitySettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An organization's own Langfuse project (1.1.0, R11-10).

    One row per organization. Both Langfuse keys are encrypted with the model credential key
    ring (``CredentialCipher.for_model_credentials``); ``encrypted_*`` columns are never
    returned by the API. ``version`` increases on every change, so process-local clients built
    from an older version are replaced.
    """

    __tablename__ = "org_observability_settings"
    __table_args__ = (
        Index("uq_org_observability_settings_org", "organization_id", unique=True),
        Index("idx_org_observability_settings_updated_by", "updated_by_id"),
        CheckConstraint(
            "langfuse_redaction_mode IN ('none', 'inputs', 'all')",
            name="redaction_mode_allowed",
        ),
        CheckConstraint(
            "langfuse_sample_rate >= 0 AND langfuse_sample_rate <= 1",
            name="sample_rate_range",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    langfuse_host: Mapped[str] = mapped_column(String(512), nullable=False)
    encrypted_langfuse_public_key: Mapped[str] = mapped_column(Text, nullable=False)
    encrypted_langfuse_secret_key: Mapped[str] = mapped_column(Text, nullable=False)
    encryption_key_id: Mapped[str] = mapped_column(String(128), nullable=False)
    encryption_algorithm: Mapped[str] = mapped_column(String(64), nullable=False)
    public_key_last4: Mapped[str] = mapped_column(String(4), nullable=False)
    langfuse_redaction_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )
    langfuse_sample_rate: Mapped[float] = mapped_column(
        Float, nullable=False, default=1.0, server_default="1.0"
    )
    langfuse_capture_input_output: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    updated_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
