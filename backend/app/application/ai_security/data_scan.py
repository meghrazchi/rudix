"""Data scan policies applied to one document (R19-06).

``load_plan`` finds the policies that cover it (``None``: the installation's ``DLP_*``
settings apply, exactly as without this module). ``scan`` runs their detectors with no
transaction open, and ``record`` writes the result in one short transaction under the
document's row lock, so a scan during ingestion and a rescan cannot overwrite each other half
way. ``record`` is idempotent: the same text gives the same rows.

Matched text never leaves ``scan``: findings are counts, pages, and chunk numbers.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.content_check import detect
from app.application.ai_security.gate import data_scan
from app.application.ai_security.topic_matching import SessionFactory
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import DATA_SCAN_DOCUMENTS_TOTAL, count
from app.db.session import SessionLocal
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.ai_security.content.engine import Detection, Segment
from app.domains.ai_security.content.scan_policy import (
    PolicySpec,
    ScanDecision,
    ScanPlan,
    decide,
    dlp_result,
)
from app.domains.ai_security.repositories.content_detectors import ContentDetectorRepository
from app.domains.ai_security.repositories.data_scan import (
    DataScanPolicyRepository,
    Places,
    ScanTargetRepository,
)
from app.domains.ai_security.repositories.findings import FindingRepository
from app.domains.ai_security.services.content_detector_service import spec_of
from app.domains.ai_security.services.over_sharing import over_shared_documents
from app.domains.documents.services.dlp_service import DlpScanResult
from app.models.ai_content import (
    ConfidenceBand,
    ContentDetectorKind,
    ContentFinding,
    DataScanPolicy,
    FindingStatus,
    ScanAction,
    ScanScope,
)
from app.models.document import Document

_logger = get_logger("events.ai_security")
_policies = DataScanPolicyRepository()
_detectors = ContentDetectorRepository()
_targets = ScanTargetRepository()
_findings = FindingRepository()
_audit = AuditLogService()


@dataclass(frozen=True)
class ScanResult:
    plan: ScanPlan
    detections: tuple[Detection, ...]
    decision: ScanDecision


def _covers(policy: DataScanPolicy, places: Places) -> bool:
    if policy.scope == ScanScope.collections.value:
        return any(str(item) in policy.collection_ids for item in places.collection_ids)
    if policy.scope == ScanScope.connector_sources.value:
        return any(str(item) in policy.source_ids for item in places.source_ids)
    return True


async def load_plan(
    session: AsyncSession, organization_id: UUID, places: Places
) -> ScanPlan | None:
    """The covering policies that have at least one enabled detector."""
    rows = await _policies.list_all(
        session,
        organization_id=organization_id,
        limit=settings.ai_security_max_data_scan_policies,
        only_enabled=True,
    )
    covering = [row for row in rows if _covers(row, places)]
    if not covering:
        return None
    detectors = await _detectors.enabled(
        session,
        organization_id=organization_id,
        limit=settings.ai_security_max_content_detectors,
        ids={UUID(item) for row in covering for item in row.detector_ids},
    )
    known = {row.id for row in detectors}
    policies = tuple(
        PolicySpec(
            id=row.id,
            action=ScanAction(row.action),
            detector_ids=frozenset(known).intersection(UUID(item) for item in row.detector_ids),
            min_findings=row.min_findings,
            min_confidence=ConfidenceBand(row.min_confidence),
        )
        for row in covering
        if any(UUID(item) in known for item in row.detector_ids)
    )
    if not policies:
        return None
    used = frozenset[UUID]().union(*(policy.detector_ids for policy in policies))
    return ScanPlan(policies, tuple(spec_of(row) for row in detectors if row.id in used))


async def load_document_plan(
    session: AsyncSession, organization_id: UUID, document_id: UUID
) -> ScanPlan | None:
    places = await _targets.places(
        session, organization_id=organization_id, document_id=document_id
    )
    return await load_plan(session, organization_id, places)


async def scan(
    organization_id: UUID,
    plan: ScanPlan,
    segments: Sequence[Segment],
    *,
    document_id: UUID,
    session_factory: SessionFactory = SessionLocal,
) -> ScanResult:
    detections = await detect(
        organization_id, plan.detectors, segments, session_factory=session_factory
    )
    async with session_factory() as session:
        rows = await _findings.for_document(
            session, organization_id=organization_id, document_id=document_id
        )
    accepted = {
        row.detector_id: row.match_count
        for row in rows
        if row.status == FindingStatus.accepted.value
    }
    return ScanResult(plan, tuple(detections), decide(plan, detections, accepted))


async def record(
    organization_id: UUID,
    document_id: UUID,
    result: ScanResult | None,
    *,
    source: str,
    session_factory: SessionFactory = SessionLocal,
) -> bool:
    """Store what ``scan`` found; ``None``: no policy covers the document any more, so a
    restriction ends. Returns False when the document is gone.

    ``source`` is ``ingestion`` or ``rescan``. A rescan never quarantines a document that is
    in use: it keeps it from the assistant instead and leaves the finding for a person."""
    now = datetime.now(UTC)
    restrict = result is not None and (
        result.decision.restricts or (source == "rescan" and result.decision.blocks)
    )
    async with session_factory() as session, session.begin():
        document = (
            await session.execute(
                select(Document)
                .where(Document.id == document_id, Document.organization_id == organization_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if document is None:
            return False
        changed = document.restricted_from_ai != restrict
        document.restricted_from_ai = restrict
        if result is not None:
            document.data_scanned_at = now
            document.dlp_scan_result = dlp_result(result.decision, result.detections).to_dict()
            if restrict and result.decision.blocks:
                document.dlp_scan_result["action"] = "warn"
            await _store_findings(session, document, result.detections, now)
        if changed:
            await _audit.record(
                session,
                organization_id=organization_id,
                user_id=None,
                action="ai_security.document.restricted"
                if restrict
                else "ai_security.document.unrestricted",
                resource_type="document",
                resource_id=document_id,
                metadata={
                    "source": source,
                    "incomplete": bool(result and result.decision.incomplete),
                    "policy_ids": [str(item) for item in result.decision.policy_ids]
                    if result
                    else [],
                },
                required=True,
            )
    outcome = "restricted" if restrict else (result.decision.action.value if result else "allow")
    count(DATA_SCAN_DOCUMENTS_TOTAL, source=source, outcome=outcome)
    _logger.info(
        "ai_security.document_scanned",
        organization_id=str(organization_id),
        document_id=str(document_id),
        source=source,
        outcome=outcome,
        findings=sum(item.count for item in result.detections) if result else 0,
        incomplete=bool(result and result.decision.incomplete),
    )
    return True


async def _store_findings(
    session: AsyncSession, document: Document, detections: Sequence[Detection], now: datetime
) -> None:
    rows = {
        row.detector_id: row
        for row in await _findings.for_document(
            session, organization_id=document.organization_id, document_id=document.id
        )
    }
    if not rows and not any(item.count for item in detections):
        return
    over_shared = document.id in await over_shared_documents(
        session, organization_id=document.organization_id, document_ids=[document.id], now=now
    )
    for found in detections:
        row = rows.get(found.detector_id)
        if found.count == 0:
            # A check that did not finish proves nothing about an earlier finding.
            if row is not None and found.error is None:
                row.status = FindingStatus.remediated.value
                row.match_count, row.locations = 0, []
            continue
        if row is None:
            row = ContentFinding(
                organization_id=document.organization_id,
                document_id=document.id,
                detector_id=found.detector_id,
                status=FindingStatus.open.value,
                match_count=0,
                first_seen_at=now,
            )
            session.add(row)
        elif row.status == FindingStatus.remediated.value or found.count > row.match_count:
            # Gone and back, or an accepted finding that grew: somebody has to look again.
            row.status = FindingStatus.open.value
            row.reviewed_by_id, row.reviewed_at = None, None
        row.document_version_id = document.current_version_id
        row.detector_version = found.version
        row.match_count = found.count
        row.confidence = found.band.value
        row.locations = [
            {"page": place.page, "chunk_index": place.chunk_index, "count": place.count}
            for place in found.locations
        ]
        row.over_shared = over_shared
        row.last_seen_at = now


async def scan_connector_text(
    session: AsyncSession,
    *,
    organization_id: UUID,
    collection_id: UUID | None,
    external_item_id: UUID,
    document_id: UUID | None,
    text: str,
) -> DlpScanResult | None:
    """The decision before a synced file is stored; ``None``: the connector's own rule applies.

    The caller holds a transaction, so topics, which need a model, are left to the ingestion
    stage, and so are the findings and a restriction. Only a block counts here."""
    if not await data_scan.enabled(session, organization_id):
        return None
    places = (
        await _targets.places(session, organization_id=organization_id, document_id=document_id)
        if document_id is not None
        else Places()
    )
    source_id = await _targets.source_of_item(
        session, organization_id=organization_id, external_item_id=external_item_id
    )
    places.collection_ids.update({collection_id} if collection_id else ())
    places.source_ids.update({source_id} if source_id else ())
    plan = await load_plan(session, organization_id, places)
    if plan is None:
        return None
    patterns = tuple(item for item in plan.detectors if item.kind is not ContentDetectorKind.topic)
    detections = (
        await detect(organization_id, patterns, [Segment(text)]) if text and patterns else []
    )
    return dlp_result(decide(plan, detections, {}), detections)
