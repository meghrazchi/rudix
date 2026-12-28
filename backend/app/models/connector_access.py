"""Who can see synced items in their source (connector expansion, C0a).

``external_item_access`` holds one row per item with the reported mode; a missing row means
unknown. Readers point at people and groups of the source; group members are stored once per
group, so a membership change touches no item. People are matched to Rudix users at the time
of the check: by the email the provider verified, or by the account a member linked
(``connector_account_link.py``).
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin


def _parent(target: str) -> Mapped[UUID]:
    return mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{target}.id", ondelete="CASCADE"), nullable=False
    )


class ExternalPrincipal(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A person or group of a connected source."""

    __tablename__ = "external_principals"
    __table_args__ = (
        UniqueConstraint(
            "connection_id", "kind", "provider_id", name="uq_external_principals_provider_id"
        ),
        CheckConstraint("kind IN ('user', 'group')", name="kind_allowed"),
        Index("idx_external_principals_org_email", "organization_id", "email"),
    )

    organization_id: Mapped[UUID] = _parent("organizations")
    connection_id: Mapped[UUID] = _parent("connector_connections")
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_id: Mapped[str] = mapped_column(String(255), nullable=False)
    # Lower case; people only, and only when the provider verified it.
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    # Groups only: when the members were last read. NULL: never, so the group grants nothing.
    members_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class ExternalGroupMember(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "external_group_members"
    __table_args__ = (
        UniqueConstraint("group_id", "member_id", name="uq_external_group_members_member"),
        Index("idx_external_group_members_member", "member_id"),
        Index("idx_external_group_members_org", "organization_id"),
    )

    organization_id: Mapped[UUID] = _parent("organizations")
    group_id: Mapped[UUID] = _parent("external_principals")
    member_id: Mapped[UUID] = _parent("external_principals")


class ExternalItemAccess(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "external_item_access"
    __table_args__ = (
        UniqueConstraint("external_item_id", name="uq_external_item_access_item"),
        CheckConstraint(
            "mode IN ('public_in_source', 'restricted', 'unknown')", name="mode_allowed"
        ),
        Index("idx_external_item_access_connection", "connection_id", "mode"),
        Index("idx_external_item_access_org", "organization_id"),
    )

    organization_id: Mapped[UUID] = _parent("organizations")
    connection_id: Mapped[UUID] = _parent("connector_connections")
    external_item_id: Mapped[UUID] = _parent("external_items")
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    # ``ItemAccess.digest()``: an unchanged value writes nothing.
    access_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class ExternalItemReader(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "external_item_readers"
    __table_args__ = (
        UniqueConstraint("external_item_id", "principal_id", name="uq_external_item_readers_item"),
        Index("idx_external_item_readers_principal", "principal_id"),
        Index("idx_external_item_readers_org", "organization_id"),
    )

    organization_id: Mapped[UUID] = _parent("organizations")
    external_item_id: Mapped[UUID] = _parent("external_items")
    principal_id: Mapped[UUID] = _parent("external_principals")
