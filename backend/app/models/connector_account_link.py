"""Which account of a connected source belongs to a member, proven by signing in there.

``provider_user_id`` is the id the connector uses for readers of items. A row adds what that
account may read in this one connection. No token, name, or address is kept.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class ConnectorAccountLink(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "connector_account_links"
    __table_args__ = (
        UniqueConstraint("connection_id", "user_id", name="uq_connector_account_links_user"),
        # Two members never share one account of the source.
        UniqueConstraint(
            "connection_id", "provider_user_id", name="uq_connector_account_links_account"
        ),
        # Leaving the organization ends the link, not only the access.
        ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["organization_members.organization_id", "organization_members.user_id"],
            name="fk_connector_account_links_member",
            ondelete="CASCADE",
        ),
        Index("idx_connector_account_links_member", "organization_id", "user_id"),
        Index("idx_connector_account_links_user", "user_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    connection_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("connector_connections.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    provider_user_id: Mapped[str] = mapped_column(String(255), nullable=False)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
