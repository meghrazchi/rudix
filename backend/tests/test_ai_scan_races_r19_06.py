"""Rescans next to ingestions, reviews, long documents, and documents that end their worker
(1.9.0, R19-06)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import data_scan, gate, rescan
from app.core.config import settings
from app.domains.ai_security.content.engine import Segment
from app.models.ai_content import DataScanRun, RescanTrigger
from app.models.document import Document
from app.models.outbox import OutboxMessage
from app.workers.ingestion.stages import dlp
from tests.ai_content_support import SSN_TEXT
from tests.ai_scan_support import (  # noqa: F401  (fixture)
    add_chunks,
    findings_of,
    fresh_document,
    make_detector,
    make_policy,
    scan_on,
)
from tests.ai_security_support import factory_of, make_document, make_org

pytestmark = pytest.mark.both_dialects


@pytest.fixture(autouse=True)
def _flag(scan_on: None) -> Iterator[None]:  # noqa: F811
    yield


async def _world(
    session: AsyncSession, action: str, *texts: str, documents: int = 1
) -> tuple[UUID, list[UUID], Any]:
    org, user = await make_org(session)
    ids = []
    for _ in range(documents):
        document = await make_document(session, org, user)
        if texts:
            await add_chunks(session, document, list(texts))
        ids.append(document.id)
    policy = await make_policy(session, org.id, [await make_detector(session, org.id)], action)
    await session.commit()
    return org.id, sorted(ids), policy


async def _ingest(session: AsyncSession, org_id: UUID, document_id: UUID, text: str) -> Any:
    """What the dlp stage does, without the rest of the pipeline."""
    factory = factory_of(session)
    plan = await data_scan.load_document_plan(session, org_id, document_id)
    assert plan is not None
    result = await data_scan.scan(
        org_id, plan, [Segment(text)], document_id=document_id, session_factory=factory
    )
    assert await data_scan.record_ingestion(org_id, document_id, result, session_factory=factory)
    return result


async def _set(session: AsyncSession, document_id: UUID, **values: Any) -> None:
    await session.execute(update(Document).where(Document.id == document_id).values(**values))
    await session.commit()


async def _queued(session: AsyncSession) -> int:
    stmt = select(OutboxMessage.id).where(OutboxMessage.task_name == rescan.DOCUMENT_TASK)
    return len(list(await session.scalars(stmt)))


def _meanwhile(monkeypatch: pytest.MonkeyPatch, change: Callable[[], Awaitable[Any]]) -> None:
    """Run ``change`` once, after a rescan judged the text and before it stores the result."""
    real = rescan.scan

    async def slow(*args: Any, **kwargs: Any) -> Any:
        result = await real(*args, **kwargs)
        monkeypatch.setattr(rescan, "scan", real)
        await change()
        return result

    monkeypatch.setattr(rescan, "scan", slow)


async def test_a_slow_rescan_does_not_overwrite_a_newer_text(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org_id, (target,), _ = await _world(db_session, "restrict_from_ai", "Old clean text.")
    factory = factory_of(db_session)

    async def ingestion() -> None:
        await _ingest(db_session, org_id, target, SSN_TEXT)
        await _set(db_session, target, status="processing")

    _meanwhile(monkeypatch, ingestion)
    assert not await rescan.rescan_document(org_id, target, session_factory=factory)
    document = await fresh_document(db_session, target)
    assert document.restricted_from_ai
    assert [row.status for row in await findings_of(db_session, target)] == ["open"]
    assert await _queued(db_session) == 0, "its ingestion settles it"

    async def indexed_again() -> None:
        await add_chunks(db_session, document, [SSN_TEXT], index_version="v2")
        await db_session.commit()

    await _set(db_session, target, status="indexed", restricted_from_ai=False)
    _meanwhile(monkeypatch, indexed_again)
    assert not await rescan.rescan_document(org_id, target, session_factory=factory)
    assert not (await fresh_document(db_session, target)).restricted_from_ai
    assert await _queued(db_session) == 1
    assert await rescan.rescan_document(org_id, target, session_factory=factory)
    assert (await fresh_document(db_session, target)).restricted_from_ai


async def test_a_slow_rescan_does_not_apply_an_old_policy(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org_id, (target,), policy = await _world(db_session, "restrict_from_ai", SSN_TEXT)
    factory = factory_of(db_session)

    async def milder() -> None:
        policy.action = "warn"
        await db_session.commit()

    _meanwhile(monkeypatch, milder)
    assert not await rescan.rescan_document(org_id, target, session_factory=factory)
    assert not (await fresh_document(db_session, target)).restricted_from_ai
    assert await _queued(db_session) == 1


@pytest.mark.parametrize("status", ["uploaded", "processing", "deleting", "deleted"])
async def test_a_document_that_something_else_works_on_is_not_rescanned(
    db_session: AsyncSession, status: str
) -> None:
    org_id, (target,), policy = await _world(db_session, "warn", "Clean.")
    await _set(db_session, target, status=status, restricted_from_ai=True)
    factory = factory_of(db_session)
    assert not await rescan.rescan_document(org_id, target, session_factory=factory)
    policy.enabled = False
    await db_session.commit()
    assert not await rescan.rescan_document(org_id, target, session_factory=factory)
    document = await fresh_document(db_session, target)
    assert document.restricted_from_ai and document.data_scanned_at is None


async def test_an_acceptance_of_a_quarantined_document_waits_for_its_next_ingestion(
    db_session: AsyncSession,
) -> None:
    org_id, (target,), _ = await _world(db_session, "quarantine")
    result = await _ingest(db_session, org_id, target, SSN_TEXT)
    assert result.blocks
    await _set(db_session, target, status="quarantined")
    (finding,) = await findings_of(db_session, target)
    finding.status = "accepted"
    await db_session.commit()

    factory = factory_of(db_session)
    assert not await rescan.rescan_document(org_id, target, session_factory=factory)
    (finding,) = await findings_of(db_session, target)
    assert (finding.status, finding.match_count) == ("accepted", 3)
    assert not (await _ingest(db_session, org_id, target, SSN_TEXT)).blocks

    # An indexed document without stored text: nothing was read, so nothing is clean.
    await _set(db_session, target, status="indexed", restricted_from_ai=True)
    assert not await rescan.rescan_document(org_id, target, session_factory=factory)
    (finding,) = await findings_of(db_session, target)
    assert finding.status == "accepted"
    assert (await fresh_document(db_session, target)).restricted_from_ai


async def test_a_document_over_the_cap_is_not_scanned_completely(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rescan, "_MAX_CHUNKS", 3)
    texts = ("One.", "Two.", "Three.")
    org_id, (target,), policy = await _world(db_session, "restrict_from_ai", *texts)
    factory = factory_of(db_session)
    assert await rescan.rescan_document(org_id, target, session_factory=factory)
    document = await fresh_document(db_session, target)
    assert not document.restricted_from_ai and document.data_scanned_at is not None

    await add_chunks(db_session, document, [*texts, SSN_TEXT], index_version="v2")
    await db_session.commit()
    assert await rescan.rescan_document(org_id, target, session_factory=factory)
    document = await fresh_document(db_session, target)
    assert document.restricted_from_ai and document.data_scanned_at is None

    # A milder policy does not restrict it, and an incomplete scan does not lift anything.
    policy.action = "warn"
    await db_session.commit()
    assert await rescan.rescan_document(org_id, target, session_factory=factory)
    assert (await fresh_document(db_session, target)).restricted_from_ai


async def test_a_document_that_ends_its_worker_is_passed_over(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org_id, ids, _ = await _world(db_session, "warn", "Clean.", documents=2)
    run = await rescan.start_run(
        db_session, organization_id=org_id, user_id=None, trigger=RescanTrigger.manual, key="k"
    )
    await db_session.commit()
    work, tries = rescan.rescan_document, []

    async def killed(organization_id: UUID, document_id: UUID, **values: Any) -> bool:
        tries.append(document_id)
        if document_id == ids[0]:
            raise KeyboardInterrupt
        return await work(organization_id, document_id, **values)

    monkeypatch.setattr(rescan, "rescan_document", killed)
    factory = factory_of(db_session)
    for attempt in range(1, 4):
        with pytest.raises(KeyboardInterrupt):
            await rescan.run_batch(org_id, run.id, session_factory=factory)
        await db_session.execute(
            update(DataScanRun).values(next_batch_at=datetime.now(UTC) - timedelta(hours=1))
        )
        await db_session.commit()
        await db_session.refresh(run)
        assert (run.attempt_document_id, run.attempts) == (ids[0], attempt)
    while await rescan.run_batch(org_id, run.id, session_factory=factory):
        pass
    await db_session.refresh(run)
    assert tries == [ids[0], ids[0], ids[0], ids[1]]
    assert (run.status, run.documents_scanned, run.documents_failed) == ("completed", 2, 1)
    assert (run.attempt_document_id, run.attempts) == (None, 0)


async def test_a_lease_lost_before_a_document_stops_the_worker(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org_id, _, _ = await _world(db_session, "warn", "Clean.")
    run = await rescan.start_run(
        db_session, organization_id=org_id, user_id=None, trigger=RescanTrigger.manual
    )
    await db_session.commit()

    real = rescan._runs.begin_attempt

    async def late(session: AsyncSession, **values: Any) -> int:
        return await real(session, **{**values, "lease": datetime.now(UTC)})

    monkeypatch.setattr(rescan._runs, "begin_attempt", late)
    assert not await rescan.run_batch(org_id, run.id, session_factory=factory_of(db_session))
    await db_session.refresh(run)
    assert run.documents_scanned == 0


async def test_a_rescan_applies_the_rule_of_the_installation_too(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org_id, (target,), _ = await _world(db_session, "allow", SSN_TEXT)
    factory = factory_of(db_session)
    monkeypatch.setattr(settings, "dlp_action", "quarantine")
    monkeypatch.setattr(settings, "dlp_min_findings", 1)
    for enabled in (False, True):
        monkeypatch.setattr(settings, "dlp_enabled", enabled)
        assert await rescan.rescan_document(org_id, target, session_factory=factory)
        document = await fresh_document(db_session, target)
        assert (document.status, document.restricted_from_ai) == ("indexed", enabled)
        assert document.dlp_scan_result["action"] == ("warn" if enabled else "allow")


async def test_the_end_of_an_ingestion(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org_id, (target,), policy = await _world(db_session, "restrict_from_ai", "Clean.")
    seen = await data_scan.fingerprint(db_session, org_id, target)

    async def settle(document_id: UUID = target, **scanned: Any) -> bool:
        await _set(db_session, target, restricted_from_ai=True)
        await rescan.settle_ingestion(
            db_session, organization_id=org_id, document_id=document_id, scanned=scanned
        )
        await db_session.commit()
        return (await fresh_document(db_session, target)).restricted_from_ai

    assert await settle(policies=seen, keep_restricted=True)
    assert not await settle(policies=seen, keep_restricted=False)
    assert await _queued(db_session) == 0
    assert await settle(policies="other") and await _queued(db_session) == 1
    policy.enabled = False
    await db_session.commit()
    assert not await settle(), "no policy covers it"
    await settle(uuid4())

    monkeypatch.setattr(settings, "feature_enable_data_scan_policies_v2", False)
    gate.forget_all()
    assert await settle()
    assert await _queued(db_session) == 1


async def test_a_document_deleted_during_its_ingestion(db_session: AsyncSession) -> None:
    org_id, (target,), _ = await _world(db_session, "warn")
    result = await _ingest(db_session, org_id, target, "Clean.")
    factory = factory_of(db_session)
    assert not await data_scan.record_ingestion(org_id, uuid4(), result, session_factory=factory)


@pytest.mark.parametrize(("text", "restricted"), [("Clean.", False), (SSN_TEXT, True)])
async def test_an_evaluation_run_records_only_a_block(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, text: str, restricted: bool
) -> None:
    org_id, (target,), _ = await _world(db_session, "quarantine")

    async def pages(*_: Any) -> list[dict[str, Any]]:
        return [{"text": text, "page_number": 1}]

    monkeypatch.setattr(dlp, "read_pages", pages)
    context = SimpleNamespace(
        organization_id=str(org_id),
        document_id=target,
        metrics={},
        options=SimpleNamespace(persist_document_state=False),
        deps=SimpleNamespace(SessionLocal=factory_of(db_session)),
    )
    plan = await data_scan.load_document_plan(db_session, org_id, target)
    result = await dlp._scan_with_policies(context, plan)  # type: ignore[arg-type]
    assert result.blocks is restricted
    document = await fresh_document(db_session, target)
    assert document.restricted_from_ai is restricted
    assert (document.data_scanned_at is not None) is restricted
