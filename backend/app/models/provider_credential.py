from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin

# R12-03: ``rerank`` is the hosted rerank endpoint of the dedicated reranker.
PROVIDER_CREDENTIAL_PROVIDERS: tuple[str, ...] = ("openai", "anthropic", "gemini", "rerank")
PROVIDER_CREDENTIAL_STATUSES: tuple[str, ...] = ("active", "invalid", "revoked")
PROVIDER_CREDENTIAL_EVENT_TYPES: tuple[str, ...] = (
    "set",
    "rotated",
    "verified",
    "verification_failed",
    "revoked",
    "marked_invalid",
)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


class OrgProviderCredential(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An organization's own model-provider API key, encrypted at rest (1.1.0, R11-02).

    Credentials are only ever revoked, never hard-deleted: events cascade with the row, so a
    hard delete would erase history (only organization deletion may remove them).

    At most one non-revoked credential per organization and provider. ``encrypted_secret``
    must be deferred by list queries; the plaintext never leaves the cipher.
    """

    __tablename__ = "org_provider_credentials"
    __table_args__ = (
        Index("idx_org_provider_credentials_org_id", "organization_id"),
        Index("idx_org_provider_credentials_created_by", "created_by_id"),
        Index("idx_org_provider_credentials_updated_by", "updated_by_id"),
        Index(
            "uq_org_provider_credentials_org_provider_live",
            "organization_id",
            "provider",
            unique=True,
            postgresql_where=text("status != 'revoked'"),
            sqlite_where=text("status != 'revoked'"),
        ),
        CheckConstraint(
            _in_list("provider", PROVIDER_CREDENTIAL_PROVIDERS),
            name="provider_allowed",
        ),
        CheckConstraint(
            _in_list("status", PROVIDER_CREDENTIAL_STATUSES),
            name="status_allowed",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    encrypted_secret: Mapped[str] = mapped_column(Text, nullable=False)
    encryption_key_id: Mapped[str] = mapped_column(String(128), nullable=False)
    encryption_algorithm: Mapped[str] = mapped_column(String(64), nullable=False)
    secret_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    secret_last4: Mapped[str] = mapped_column(String(4), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
    last_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class OrgProviderCredentialEvent(UUIDPrimaryKeyMixin, Base):
    """Credential history, append-only by convention (no DB trigger). Holds no secret material."""

    __tablename__ = "org_provider_credential_events"
    __table_args__ = (
        Index("idx_org_provider_credential_events_org_id", "organization_id"),
        Index("idx_org_provider_credential_events_actor", "actor_user_id"),
        Index("idx_org_provider_credential_events_credential", "credential_id", "created_at"),
        CheckConstraint(
            _in_list("event_type", PROVIDER_CREDENTIAL_EVENT_TYPES),
            name="type_allowed",
        ),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    credential_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("org_provider_credentials.id", ondelete="CASCADE"),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    secret_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
