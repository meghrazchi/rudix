"""Rows that changed after the snapshot (R17-05).

Files, vectors and graph are read after the database snapshot, so a document uploaded or
edited in between may be in a file but not in the tables (or the reverse). Documents created
or updated after ``snapshot_at`` are listed in ``report.json``; the importer and the owner
can see exactly which ones. The list is capped; the report says when it was cut.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.portability.archive import ReportChange
from app.models.document import Document

MAX_CHANGES = 200


async def changes_after(
    session: AsyncSession, organization_id: UUID, snapshot_at: datetime
) -> tuple[list[ReportChange], bool]:
    """``(changes, truncated)`` for the organization's documents; ``session`` is org-bound."""
    rows = (
        await session.execute(
            select(Document.id, Document.created_at, Document.updated_at)
            .where(
                Document.organization_id == organization_id,
                or_(Document.updated_at > snapshot_at, Document.created_at > snapshot_at),
            )
            .order_by(Document.id)
            .limit(MAX_CHANGES + 1)
        )
    ).all()
    changes = [
        ReportChange(
            table="documents",
            id=str(row.id),
            change="created" if _after(row.created_at, snapshot_at) else "updated",
        )
        for row in rows[:MAX_CHANGES]
    ]
    return changes, len(rows) > MAX_CHANGES


def _after(value: datetime, moment: datetime) -> bool:
    if value.tzinfo is None:  # SQLite returns naive UTC
        value = value.replace(tzinfo=moment.tzinfo)
    return value > moment
