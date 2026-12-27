"""Remove what results took from a document that is being deleted (AU-05)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations.waking import DOCUMENTS, request_wake
from app.models.automation_result import AutomationResultPart, AutomationResultSource


async def forget_document(
    session: AsyncSession, *, organization_id: UUID, document_id: UUID
) -> None:
    """In the transaction that marks the document as deleted, after its row was written.

    A run that saves at the same moment holds the document row, so its parts are found here.
    What automations remember (ID and marker, no text) stays, to count the removed document."""
    parts = select(AutomationResultSource.part_id).where(
        AutomationResultSource.organization_id == organization_id,
        AutomationResultSource.document_id == document_id,
    )
    await session.execute(
        delete(AutomationResultPart).where(
            AutomationResultPart.organization_id == organization_id,
            AutomationResultPart.id.in_(parts),
        )
    )
    await request_wake(session, organization_id=organization_id, reason=DOCUMENTS)
