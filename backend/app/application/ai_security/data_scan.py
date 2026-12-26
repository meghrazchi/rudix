"""Data scan policies applied to one document (R19-06).

``load_plan`` finds the policies that cover it (``None``: only the installation's ``DLP_*``
settings apply, exactly as without this module). ``scan`` runs their detectors with no
transaction open. ``record_ingestion`` and ``record_rescan`` write the result in one short
transaction under the document's row lock; a rescan that read an older text, or older
policies, writes nothing. Both are idempotent: the same text gives the same rows.

``record_leftover`` is for a document whose last ingestion did not finish. Its stored text is
not the text that people see as the document, so the scan may only make things stricter.

Matched text never leaves ``scan``: findings are counts, pages, and chunk numbers.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from uuid import UUID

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
    stricter,
)
from app.domains.ai_security.repositories.content_detectors import ContentDetectorRepository
from app.domains.ai_security.repositories.data_scan import (
    LEFTOVER_STATUSES,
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
from app.models.enums import DocumentStatus

TEXT_TOO_LONG = "text_too_long"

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
    # Detector -> match count of the findings that were accepted before this scan.
    accepted: Mapping[UUID, int] = field(default_factory=dict)
    installation: DlpScanResult | None = None

    @property
    def dlp(self) -> DlpScanResult:
        return stricter(dlp_result(self.decision, self.detections), self.installation)

    @property
    def blocks(self) -> bool:
        return self.dlp.action in ("quarantine", "reject")

    @property
    def keeps_away(self) -> bool:
        """From the assistant: a document that is to be blocked is not less restricted."""
        return self.decision.restricts or self.blocks

    @property
    def fingerprint(self) -> str:
        """Of the policies and of the accepted findings that this result leaves accepted."""
        found = {item.detector_id: item for item in self.detections}
        still = [
            detector_id
            for detector_id, accepted in self.accepted.items()
            if (item := found.get(detector_id)) is None
            or (item.count <= accepted if item.count else item.error is not None)
        ]
        return self.plan.fingerprint(still)


@dataclass(frozen=True)
class IndexState:
    """Which text of a document is stored."""

    status: str
    version_id: UUID | None
    index_version: str | None
    chunks_created_at: datetime | None

    @property
    def leftover(self) -> bool:
        return self.status in LEFTOVER_STATUSES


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


async def _accepted(
    session: AsyncSession, organization_id: UUID, document_id: UUID
) -> dict[UUID, int]:
    rows = await _findings.for_document(
        session, organization_id=organization_id, document_id=document_id
    )
    return {
        row.detector_id: row.match_count
        for row in rows
        if row.status == FindingStatus.accepted.value
    }


async def fingerprint(
    session: AsyncSession, organization_id: UUID, document_id: UUID
) -> str | None:
    """Of the policies that cover the document now; ``None``: none do."""
    plan = await load_document_plan(session, organization_id, document_id)
    if plan is None:
        return None
    return plan.fingerprint(await _accepted(session, organization_id, document_id))


async def scan(
    organization_id: UUID,
    plan: ScanPlan,
    segments: Sequence[Segment],
    *,
    document_id: UUID,
    installation: DlpScanResult | None = None,
    truncated: bool = False,
    session_factory: SessionFactory = SessionLocal,
) -> ScanResult:
    """``installation``: what the ``DLP_*`` settings say about the same text. ``truncated``:
    ``segments`` are not the whole text, so no detector proves that it is clean."""
    detections = await detect(
        organization_id, plan.detectors, segments, session_factory=session_factory
    )
    if truncated:
        detections = [replace(item, error=item.error or TEXT_TOO_LONG) for item in detections]
    async with session_factory() as session:
        accepted = await _accepted(session, organization_id, document_id)
    return ScanResult(
        plan, tuple(detections), decide(plan, detections, accepted), accepted, installation
    )


async def index_state(
    session: AsyncSession, organization_id: UUID, document_id: UUID
) -> IndexState | None:
    """What is stored for the document, under its row lock; ``None`` while an ingestion owns it
    or when it is gone. An ingestion that starts changes the status, so the state differs."""
    document = await _targets.lock_document(
        session, organization_id=organization_id, document_id=document_id
    )
    if document is None or document.status not in (
        DocumentStatus.indexed.value,
        *LEFTOVER_STATUSES,
    ):
        return None
    index_version, created_at = await _targets.newest_chunk(session, document_id=document_id)
    return IndexState(document.status, document.current_version_id, index_version, created_at)


async def record_ingestion(
    organization_id: UUID,
    document_id: UUID,
    result: ScanResult,
    *,
    session_factory: SessionFactory = SessionLocal,
) -> bool:
    """Store the scan of a new text before it is indexed. The chunks of the old text are still
    served until ``finalize``, so this may restrict the document but never lift a restriction
    (``rescan.settle_ingestion`` does). Returns False when the document is gone."""
    async with session_factory() as session, session.begin():
        document = await _targets.lock_document(
            session, organization_id=organization_id, document_id=document_id
        )
        if document is None:
            return False
        await _write(session, document, result, source="ingestion")
        if result.keeps_away:
            await set_restriction(session, document, True, source="ingestion", result=result)
    _report(organization_id, document_id, result, source="ingestion")
    return True


async def record_rescan(
    organization_id: UUID,
    document_id: UUID,
    result: ScanResult | None,
    *,
    state: IndexState,
    session_factory: SessionFactory = SessionLocal,
) -> bool:
    """Store the scan of the indexed text ``state``; ``None``: no policy covers the document
    any more, so a restriction ends. Returns False, and writes nothing, when the document was
    indexed again, or its policies or accepted findings changed, since it was read.

    A rescan never quarantines a document that is in use: it keeps it from the assistant
    instead and leaves the finding for a person."""
    expected = result.plan.fingerprint(result.accepted) if result is not None else None
    async with session_factory() as session, session.begin():
        if await index_state(session, organization_id, document_id) != state:
            return False
        if await fingerprint(session, organization_id, document_id) != expected:
            return False
        document = await session.get_one(Document, document_id)
        if result is not None:
            await _write(session, document, result, source="rescan")
        if result is None or not result.decision.incomplete or result.keeps_away:
            restrict = result is not None and result.keeps_away
            await set_restriction(session, document, restrict, source="rescan", result=result)
    _report(organization_id, document_id, result, source="rescan")
    return True


async def record_leftover(
    organization_id: UUID,
    document_id: UUID,
    results: Sequence[ScanResult],
    *,
    state: IndexState,
    session_factory: SessionFactory = SessionLocal,
) -> bool:
    """Store the scans of the text that an unfinished ingestion left behind, one per index
    version. This may restrict the document and open or raise a finding. It never lifts a
    restriction, ends a finding, touches an accepted one, or changes the status or the recorded
    reason of it: the next ingestion does. Returns False like ``record_rescan``."""
    async with session_factory() as session, session.begin():
        if await index_state(session, organization_id, document_id) != state:
            return False
        now = datetime.now(UTC)
        current = await fingerprint(session, organization_id, document_id)
        if any(current != result.plan.fingerprint(result.accepted) for result in results):
            return False
        document = await session.get_one(Document, document_id)
        for result in results:
            await _store_findings(session, document, result.detections, now, leftover=True)
            await session.flush()
            if result.keeps_away:
                await set_restriction(session, document, True, source="rescan", result=result)
    for result in results:
        _report(organization_id, document_id, result, source="rescan")
    return True


async def set_restriction(
    session: AsyncSession,
    document: Document,
    restrict: bool,
    *,
    source: str,
    result: ScanResult | None = None,
) -> None:
    """Under the document's row lock; every change is audited."""
    if document.restricted_from_ai == restrict:
        return
    document.restricted_from_ai = restrict
    policy_ids = result.decision.policy_ids if result is not None else ()
    await _audit.record(
        session,
        organization_id=document.organization_id,
        user_id=None,
        action="ai_security.document.restricted"
        if restrict
        else "ai_security.document.unrestricted",
        resource_type="document",
        resource_id=document.id,
        metadata={
            "source": source,
            "incomplete": bool(result and result.decision.incomplete),
            "policy_ids": [str(item) for item in policy_ids],
        },
        required=True,
    )


async def _write(
    session: AsyncSession, document: Document, result: ScanResult, *, source: str
) -> None:
    now = datetime.now(UTC)
    # A scan that did not finish leaves the document among those not scanned.
    document.data_scanned_at = None if result.decision.incomplete else now
    recorded = result.dlp.to_dict()
    if source == "rescan" and result.blocks:
        recorded["action"] = "warn"
    document.dlp_scan_result = recorded
    await _store_findings(session, document, result.detections, now)


def _report(
    organization_id: UUID, document_id: UUID, result: ScanResult | None, *, source: str
) -> None:
    outcome = "allow"
    if result is not None:
        restricted = result.keeps_away and (source == "rescan" or not result.blocks)
        outcome = "restricted" if restricted else result.dlp.action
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


def _raises(row: ContentFinding, found: Detection) -> bool:
    return row.status == FindingStatus.remediated.value or (
        row.status == FindingStatus.open.value and found.count > row.match_count
    )


async def _store_findings(
    session: AsyncSession,
    document: Document,
    detections: Sequence[Detection],
    now: datetime,
    *,
    leftover: bool = False,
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
            if row is not None and found.error is None and not leftover:
                row.status = FindingStatus.remediated.value
                row.match_count, row.locations = 0, []
            continue
        if leftover and row is not None and not _raises(row, found):
            row.last_seen_at = now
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
        # The current version may be the one that was never indexed.
        row.document_version_id = None if leftover else document.current_version_id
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
    installation: DlpScanResult,
) -> DlpScanResult:
    """The decision before a synced file is stored: the connector's own rule
    (``installation``), or a stricter one of the policies that cover the file.

    The caller holds a transaction, so topics, which need a model, are left to the ingestion
    stage, and so are the findings and a restriction. Only a block counts here."""
    if not await data_scan.enabled(session, organization_id):
        return installation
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
        return installation
    patterns = tuple(item for item in plan.detectors if item.kind is not ContentDetectorKind.topic)
    detections = (
        await detect(organization_id, patterns, [Segment(text)]) if text and patterns else []
    )
    decided = dlp_result(decide(plan, detections, {}), detections)
    return stricter(decided, installation)
