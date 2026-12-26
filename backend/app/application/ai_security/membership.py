"""Scan documents again after they joined or left a collection (R19-06).

A data scan policy can cover collections, so a new or ended membership can start or end what it
says about a document. The caller changes the membership and calls this in the same
transaction. Without an enabled policy for collections nothing is queued.

Up to ``_MAX_SINGLE`` documents are queued one by one. A larger change (a dynamic rule) starts
one rescan of the organization instead, which works in small batches.
"""

from __future__ import annotations

from collections.abc import Collection as Ids
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.gate import data_scan
from app.application.ai_security.rescan import queue_document, start_run
from app.core.config import settings
from app.domains.ai_security.repositories.data_scan import DataScanPolicyRepository
from app.models.ai_content import RescanTrigger, ScanScope

_MAX_SINGLE = 50
_policies = DataScanPolicyRepository()


async def membership_matters(
    session: AsyncSession, organization_id: UUID, collection_id: UUID | None = None
) -> bool:
    """Does an enabled policy cover this collection (or, without one, any collection)?"""
    if not await data_scan.enabled(session, organization_id):
        return False
    rows = await _policies.list_all(
        session,
        organization_id=organization_id,
        limit=settings.ai_security_max_data_scan_policies,
        only_enabled=True,
    )
    return any(
        row.scope == ScanScope.collections.value
        and (collection_id is None or str(collection_id) in row.collection_ids)
        for row in rows
    )


async def queue_membership_scan(
    session: AsyncSession, organization_id: UUID, document_ids: Ids[UUID]
) -> None:
    if len(document_ids) > _MAX_SINGLE:
        await start_run(
            session,
            organization_id=organization_id,
            user_id=None,
            trigger=RescanTrigger.policy_changed,
        )
        return
    for document_id in document_ids:
        await queue_document(session, organization_id=organization_id, document_id=document_id)


async def document_moved(session: AsyncSession, organization_id: UUID, document_id: UUID) -> None:
    """One document joined or left collections."""
    if await membership_matters(session, organization_id):
        await queue_membership_scan(session, organization_id, [document_id])
