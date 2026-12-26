"""Scans documents again after a policy or detector changed, or on demand (R19-06).

One unfinished run per organization. A task works on at most
``AI_SECURITY_RESCAN_BATCH_SIZE`` documents, then queues the next batch with a pause of
``AI_SECURITY_RESCAN_PAUSE_SECONDS``, on the default queue: rescans never enter the queues that
documents are ingested on, and an organization uses at most one worker at a time.

``cursor_document_id`` and the counters move in one statement per document, together with the
lease (``next_batch_at``). A worker that is killed loses the one document it was working on; the
sweep queues the run again when the lease is over. A redelivered or doubled task finds the
lease taken and stops. A document that fails is counted, logged, and passed over; so is one
whose scan killed its worker ``_MAX_ATTEMPTS`` times. A scan that did not finish (a detector
failed, or the text is too long) counts as failed too.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from enum import IntEnum
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.ai_security.data_scan import (
    IndexState,
    ScanResult,
    fingerprint,
    index_state,
    load_document_plan,
    record_leftover,
    record_rescan,
    scan,
    set_restriction,
)
from app.application.ai_security.gate import data_scan
from app.application.ai_security.topic_matching import SessionFactory
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import RESCAN_DOCUMENT_ERRORS_TOTAL, RESCAN_RUNS_TOTAL, count
from app.db.session import SessionLocal, maintenance_session
from app.domains.ai_security.content.engine import Segment
from app.domains.ai_security.content.scan_policy import ScanPlan
from app.domains.ai_security.errors import ConflictError
from app.domains.ai_security.repositories.data_scan import (
    DataScanRunRepository,
    ScanTargetRepository,
)
from app.domains.ai_security.repositories.findings import FindingRepository
from app.domains.ai_security.services.over_sharing import over_shared_documents
from app.domains.documents.services.dlp_service import (
    DlpAction,
    DlpScanResult,
    scan_text_for_dlp,
)
from app.models.ai_content import DataScanRun, RescanStatus, RescanTrigger

RUN_TASK = "ai_security.rescan.run"
DOCUMENT_TASK = "ai_security.document.rescan"
# Longest repetition between two neighbouring chunks that is looked for.
_MAX_OVERLAP = 4_000
_MAX_CHUNKS = 20_000
_MAX_ATTEMPTS = 3
_SWEEP_PAGE = 500

_logger = get_logger("events.ai_security")
_runs = DataScanRunRepository()
_targets = ScanTargetRepository()
_findings = FindingRepository()


# --- starting ---------------------------------------------------------------------------


def _join(active: DataScanRun, trigger: RescanTrigger) -> DataScanRun:
    if trigger is RescanTrigger.manual:
        raise ConflictError("rescan_running", "A rescan is already running")
    active.restart_requested = True
    return active


async def start_run(
    session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    trigger: RescanTrigger,
    key: str | None = None,
) -> DataScanRun:
    """A new run, the run that ``key`` already started, or (after a change) the active run,
    which then starts again when it ends."""
    if key is not None:
        known = await _runs.by_key(session, organization_id=organization_id, key=key)
        if known is not None:
            return known
    active = await _runs.active(session, organization_id=organization_id)
    if active is not None:
        return _join(active, trigger)
    run = DataScanRun(
        organization_id=organization_id,
        status=RescanStatus.queued.value,
        trigger=trigger.value,
        idempotency_key=key or f"{trigger.value}:{uuid4()}",
        documents_total=await _targets.count_documents(session, organization_id=organization_id),
        next_batch_at=datetime.now(UTC),
        requested_by_id=user_id,
    )
    try:
        async with session.begin_nested():
            session.add(run)
    except IntegrityError:
        # Another request started one at the same moment.
        active = await _runs.active(session, organization_id=organization_id)
        if active is None:
            raise ConflictError("rescan_running", "A rescan is already running") from None
        return _join(active, trigger)
    await outbox.enqueue(
        session,
        organization_id=organization_id,
        task_name=RUN_TASK,
        kwargs={"organization_id": str(organization_id), "run_id": str(run.id)},
        dedupe_key=f"rescan:{run.id}",
    )
    return run


async def queue_document(
    session: AsyncSession, *, organization_id: UUID, document_id: UUID
) -> None:
    await outbox.enqueue(
        session,
        organization_id=organization_id,
        task_name=DOCUMENT_TASK,
        kwargs={"organization_id": str(organization_id), "document_id": str(document_id)},
    )


async def settle_ingestion(
    session: AsyncSession,
    *,
    organization_id: UUID,
    document_id: UUID,
    scanned: Mapping[str, Any],
) -> None:
    """In the transaction that writes ``indexed``, which is when the new text replaces the
    old one. ``scanned``: the metrics of the dlp stage.

    When policies, detectors, the places of the document, or accepted findings changed since
    that stage, the document is scanned again, because the rescan of such a change only sees
    documents that are indexed. Otherwise a restriction that the new text does not need ends."""
    if not await data_scan.enabled(session, organization_id):
        return
    if await fingerprint(session, organization_id, document_id) != scanned.get("policies"):
        await queue_document(session, organization_id=organization_id, document_id=document_id)
    elif not scanned.get("keep_restricted"):
        document = await _targets.lock_document(
            session, organization_id=organization_id, document_id=document_id
        )
        if document is not None:
            await set_restriction(session, document, False, source="ingestion")


# --- one document -----------------------------------------------------------------------


def without_overlap(previous: str, text: str) -> str:
    """``text`` without the beginning that repeats the end of ``previous``. Chunks overlap,
    and a match in the overlap must count once."""
    head, tail = text[:_MAX_OVERLAP], previous[-_MAX_OVERLAP:]
    # The prefix function of head + separator + tail: its last value is the overlap.
    joined = [*head, None, *tail]
    border = [0] * len(joined)
    for index in range(1, len(joined)):
        length = border[index - 1]
        while length and joined[index] != joined[length]:
            length = border[length - 1]
        border[index] = length + (joined[index] == joined[length])
    return text[border[-1] :] if head and tail else text


def _segments(passages: list[tuple[int, int | None, str]]) -> list[Segment]:
    segments: list[Segment] = []
    previous = ""
    for number, page, text in passages:
        rest = without_overlap(previous, text)
        previous = text
        if rest.strip():
            segments.append(Segment(text=rest, page=page, chunk_index=number))
    return segments


def _installation_rule(segments: list[Segment]) -> DlpScanResult | None:
    if not settings.dlp_enabled:
        return None
    return scan_text_for_dlp(
        "\n".join(item.text for item in segments),
        action=cast(DlpAction, settings.dlp_action),
        min_findings=settings.dlp_min_findings,
    )


type _Passages = list[tuple[int, int | None, str]]


async def _read(
    session: AsyncSession, organization_id: UUID, document_id: UUID, state: IndexState
) -> tuple[ScanPlan | None, list[_Passages]]:
    """The texts to scan: the indexed one, or every one that is left over."""
    plan = await load_document_plan(session, organization_id, document_id)
    if plan is None:
        return None, []
    versions = [state.index_version]
    if state.leftover:
        versions = await _targets.index_versions(session, document_id=document_id)
    texts = [
        await _targets.passages(
            session,
            organization_id=organization_id,
            document_id=document_id,
            index_version=version,
            # One more than the cap: a longer document must not pass as scanned.
            limit=_MAX_CHUNKS + 1,
        )
        for version in versions
    ]
    return plan, [passages for passages in texts if passages]


class RescanOutcome(IntEnum):
    """``nothing`` is false: nothing was stored."""

    nothing = 0
    stored = 1
    incomplete = 2


async def _scan_text(
    organization_id: UUID,
    document_id: UUID,
    plan: ScanPlan,
    passages: _Passages,
    session_factory: SessionFactory,
) -> ScanResult:
    segments = await asyncio.to_thread(_segments, passages[:_MAX_CHUNKS])
    return await scan(
        organization_id,
        plan,
        segments,
        document_id=document_id,
        installation=await asyncio.to_thread(_installation_rule, segments),
        truncated=len(passages) > _MAX_CHUNKS,
        session_factory=session_factory,
    )


async def rescan_document(
    organization_id: UUID, document_id: UUID, *, session_factory: SessionFactory = SessionLocal
) -> RescanOutcome:
    """Scan one document from its stored chunks. ``nothing``: an ingestion is working on it
    (and scans it), it has no text here, or it changed while it was scanned; then it is queued
    again. A document whose last ingestion did not finish can only become stricter
    (``record_leftover``)."""
    async with session_factory() as session, session.begin():
        state = await index_state(session, organization_id, document_id)
        if state is None:
            return RescanOutcome.nothing
        plan, texts = await _read(session, organization_id, document_id, state)
    if not texts and (plan is not None or state.leftover):
        # Nothing was read, which does not mean that nothing is there. Without a plan a
        # restriction ends, but not on text that is left over.
        return RescanOutcome.nothing
    results = [
        await _scan_text(organization_id, document_id, plan, passages, session_factory)
        for passages in texts
        if plan is not None
    ]
    if state.leftover:
        stored = await record_leftover(
            organization_id, document_id, results, state=state, session_factory=session_factory
        )
    else:
        stored = await record_rescan(
            organization_id,
            document_id,
            results[0] if results else None,
            state=state,
            session_factory=session_factory,
        )
    if not stored:
        async with session_factory() as session, session.begin():
            if await index_state(session, organization_id, document_id) is not None:
                await queue_document(
                    session, organization_id=organization_id, document_id=document_id
                )
        return RescanOutcome.nothing
    if any(result.decision.incomplete for result in results):
        return RescanOutcome.incomplete
    return RescanOutcome.stored


# --- one batch --------------------------------------------------------------------------


class _TooManyAttemptsError(Exception):
    """The scan of this document ended its worker each time."""


def _lease() -> datetime:
    return datetime.now(UTC) + timedelta(seconds=settings.ai_security_rescan_lease_seconds)


async def run_batch(
    organization_id: UUID, run_id: UUID, *, session_factory: SessionFactory = SessionLocal
) -> bool:
    """Work on the next documents; True when the caller must queue another batch."""
    lease = _lease()
    size = settings.ai_security_rescan_batch_size
    async with session_factory() as session, session.begin():
        run = await _runs.lock_due(session, run_id=run_id, now=datetime.now(UTC))
        if run is None or run.organization_id != organization_id:
            return False
        if not await data_scan.enabled(session, organization_id):
            _finish(run, RescanStatus.failed)
            return False
        run.status = RescanStatus.running.value
        run.next_batch_at = lease
        documents = await _targets.next_documents(
            session, organization_id=organization_id, after=run.cursor_document_id, limit=size
        )
    for document_id in documents:
        async with session_factory() as session, session.begin():
            attempt = await _runs.begin_attempt(
                session, run_id=run_id, lease=lease, document_id=document_id
            )
        if not attempt:
            return False
        failed = False
        try:
            if attempt > _MAX_ATTEMPTS:
                raise _TooManyAttemptsError
            outcome = await rescan_document(
                organization_id, document_id, session_factory=session_factory
            )
            failed = outcome == RescanOutcome.incomplete
        except Exception as exc:
            failed = True
            count(RESCAN_DOCUMENT_ERRORS_TOTAL)
            _logger.error(
                "ai_security.rescan_document_failed",
                organization_id=str(organization_id),
                document_id=str(document_id),
                run_id=str(run_id),
                error_type=type(exc).__name__,
            )
        renewed = _lease()
        async with session_factory() as session, session.begin():
            ours = await _runs.advance(
                session,
                run_id=run_id,
                lease=lease,
                cursor=document_id,
                failed=failed,
                next_batch_at=renewed,
            )
        if not ours:
            return False
        lease = renewed
    return await _end_batch(session_factory, run_id, more=len(documents) == size)


def _finish(run: DataScanRun, status: RescanStatus) -> None:
    run.status = status.value
    run.finished_at = datetime.now(UTC)
    count(RESCAN_RUNS_TOTAL, outcome=status.value)
    _logger.info(
        "ai_security.rescan_finished",
        organization_id=str(run.organization_id),
        run_id=str(run.id),
        status=status.value,
        documents_scanned=run.documents_scanned,
        documents_failed=run.documents_failed,
    )


async def _end_batch(session_factory: SessionFactory, run_id: UUID, *, more: bool) -> bool:
    async with session_factory() as session, session.begin():
        run = await session.get(DataScanRun, run_id, with_for_update=True, populate_existing=True)
        if run is None:
            return False
        if not more and run.restart_requested:
            # A policy or detector changed on the way: the first documents saw the old one.
            run.restart_requested = False
            run.cursor_document_id = None
            run.documents_scanned = run.documents_failed = 0
            run.documents_total = await _targets.count_documents(
                session, organization_id=run.organization_id
            )
            more = True
        if more:
            run.next_batch_at = datetime.now(UTC)
        else:
            _finish(run, RescanStatus.completed)
    return more


async def resume_overdue(
    send: Callable[[UUID, UUID], Any], *, session_factory: SessionFactory = maintenance_session
) -> int:
    """Queue the runs whose next batch did not come (a lost task or a killed worker)."""
    grace = timedelta(seconds=2 * settings.ai_security_rescan_pause_seconds + 60)
    async with session_factory() as session:
        due = await _runs.due(session, before=datetime.now(UTC) - grace, limit=_SWEEP_PAGE)
    for organization_id, run_id in due:
        send(organization_id, run_id)
    return len(due)


# --- over-shared ------------------------------------------------------------------------


async def _next_owner(
    session_factory: SessionFactory, after: UUID, start: UUID, wrapped: bool
) -> tuple[UUID | None, bool]:
    async with session_factory() as session:
        found = await _findings.organizations_with_findings(session, after=after, limit=1)
        if not found and not wrapped:
            wrapped = True
            found = await _findings.organizations_with_findings(session, after=None, limit=1)
    if not found or (wrapped and found[0] > start):
        return None, wrapped
    return found[0], wrapped


async def refresh_over_shared(
    *, session_factory: SessionFactory = maintenance_session, start: UUID | None = None
) -> dict[str, int]:
    """Compute the flag again for every document with a finding, so it follows changed
    collections, access lists, links, and bot channels within one interval. The round starts
    at a random organization, so the cap never leaves out the same ones."""
    first = start or uuid4()
    limit = settings.ai_security_over_shared_max_documents
    checked = changed = 0
    owner, wrapped = await _next_owner(session_factory, first, first, False)
    while owner is not None and checked < limit:
        after: UUID | None = None
        documents: list[UUID] = []
        while checked < limit and (after is None or len(documents) == _SWEEP_PAGE):
            async with session_factory() as session, session.begin():
                documents = await _findings.documents_with_findings(
                    session, organization_id=owner, after=after, limit=_SWEEP_PAGE
                )
                if not documents:
                    break
                changed += await _findings.set_over_shared(
                    session,
                    organization_id=owner,
                    document_ids=documents,
                    over_shared=await over_shared_documents(
                        session, organization_id=owner, document_ids=documents
                    ),
                )
            checked += len(documents)
            after = documents[-1]
        owner, wrapped = await _next_owner(session_factory, owner, first, wrapped)
    if owner is not None:
        _logger.warning("ai_security.over_shared_capped", documents=checked)
    return {"documents": checked, "changed": changed}
