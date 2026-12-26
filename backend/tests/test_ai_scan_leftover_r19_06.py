"""Rescans of documents whose last ingestion did not finish (1.9.0, R19-06): their text from
before is still stored, and the assistant may read it."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import data_scan, rescan
from app.application.ai_security.rescan import RescanOutcome
from app.domains.ai_security.content.engine import Detection
from app.domains.connectors.services.source_provenance import SourceProvenanceService
from app.models.ai_content import ConfidenceBand, ContentDetectorKind, DataScanRun, RescanTrigger
from app.models.document import Document, DocumentChunk
from app.models.outbox import OutboxMessage
from app.models.usage import AuditLog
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
LEFTOVER = ["failed", "quarantined", "blocked"]


@pytest.fixture(autouse=True)
def _flag(scan_on: None) -> Iterator[None]:  # noqa: F811
    yield


class World:
    """One document, and a policy with one detector that covers it."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def build(self, *texts: str, status: str, action: str = "restrict_from_ai") -> World:
        self.org, self.user = await make_org(self.session)
        document = await make_document(self.session, self.org, self.user)
        if texts:
            await add_chunks(self.session, document, list(texts))
        self.document_id: UUID = document.id
        self.detector = await make_detector(self.session, self.org.id)
        self.policy = await make_policy(self.session, self.org.id, [self.detector], action)
        await self.set(status=status)
        return self

    async def set(self, **values: Any) -> None:
        stmt = update(Document).where(Document.id == self.document_id).values(**values)
        await self.session.execute(stmt)
        await self.session.commit()

    async def scan(self) -> RescanOutcome:
        return await rescan.rescan_document(
            self.org.id, self.document_id, session_factory=factory_of(self.session)
        )

    async def document(self) -> Document:
        return await fresh_document(self.session, self.document_id)

    async def finding(self) -> Any:
        (found,) = await findings_of(self.session, self.document_id)
        return found

    async def queued(self) -> int:
        stmt = select(OutboxMessage.id).where(OutboxMessage.task_name == rescan.DOCUMENT_TASK)
        return len(list(await self.session.scalars(stmt)))

    async def run(self) -> DataScanRun:
        run = await rescan.start_run(
            self.session, organization_id=self.org.id, user_id=None, trigger=RescanTrigger.manual
        )
        await self.session.commit()
        factory = factory_of(self.session)
        while await rescan.run_batch(self.org.id, run.id, session_factory=factory):
            pass
        await self.session.refresh(run)
        return run

    async def read_by_assistant(self) -> int:
        stmt = select(DocumentChunk.id).where(DocumentChunk.document_id == self.document_id)
        chunks = [
            SimpleNamespace(document_id=self.document_id, chunk_id=item)
            for item in await self.session.scalars(stmt)
        ]
        kept = await SourceProvenanceService().filter_active_chunks(
            self.session, organization_id=self.org.id, chunks=chunks
        )
        return len(kept)


@pytest.fixture
def world(db_session: AsyncSession) -> World:
    return World(db_session)


@pytest.mark.parametrize("status", LEFTOVER)
async def test_a_run_keeps_the_old_text_from_the_assistant(world: World, status: str) -> None:
    await world.build("Nothing here.", SSN_TEXT, status=status)
    await world.set(dlp_scan_result={"action": "quarantine"})
    assert await world.read_by_assistant() == 2
    run = await world.run()
    assert (run.status, run.documents_total, run.documents_scanned) == ("completed", 1, 1)
    assert run.documents_failed == 0
    document, finding = await world.document(), await world.finding()
    assert document.restricted_from_ai and await world.read_by_assistant() == 0
    assert document.status == status
    assert document.dlp_scan_result == {"action": "quarantine"}, "why it was held back"
    assert (finding.status, finding.match_count) == ("open", 3)
    assert finding.document_version_id is None
    actions = await world.session.scalars(
        select(AuditLog.action).where(AuditLog.organization_id == world.org.id)
    )
    assert "ai_security.document.restricted" in list(actions)


@pytest.mark.parametrize("status", LEFTOVER)
async def test_a_document_without_text_is_skipped(world: World, status: str) -> None:
    await world.build(status=status)
    assert not await world.scan()
    run = await world.run()
    assert (run.status, run.documents_total, run.documents_scanned) == ("completed", 0, 0)


@pytest.mark.parametrize("covered", [True, False])
async def test_clean_old_text_lifts_and_remediates_nothing(world: World, covered: bool) -> None:
    await world.build(SSN_TEXT, status="indexed")
    assert await world.scan() == RescanOutcome.stored
    await world.session.execute(
        update(DocumentChunk)
        .where(DocumentChunk.document_id == world.document_id)
        .values(text="All clean.")
    )
    world.policy.enabled = covered
    await world.set(status="failed")
    # Without a policy there is nothing to scan; the restriction stays all the same.
    assert bool(await world.scan()) is covered
    finding = await world.finding()
    assert (finding.status, finding.match_count) == ("open", 3)
    assert (await world.document()).restricted_from_ai


@pytest.mark.parametrize(
    ("status", "count", "after"),
    [
        ("accepted", 3, ("accepted", 3)),
        ("accepted", 1, ("accepted", 1)),
        ("open", 5, ("open", 5)),
        ("open", 1, ("open", 3)),
        ("remediated", 0, ("open", 3)),
    ],
)
async def test_a_finding_only_rises(
    world: World, status: str, count: int, after: tuple[str, int]
) -> None:
    await world.build(SSN_TEXT, status="indexed")
    await world.scan()
    finding = await world.finding()
    finding.status, finding.match_count = status, count
    await world.set(status="failed", restricted_from_ai=False)
    seen = finding.last_seen_at
    assert await world.scan() == RescanOutcome.stored
    finding = await world.finding()
    assert (finding.status, finding.match_count) == after
    assert finding.last_seen_at > seen, "its retention starts again"
    # An accepted finding allows as many matches as were accepted, and no more.
    allowed = (status, count) == ("accepted", 3)
    assert (await world.document()).restricted_from_ai is not allowed


async def test_every_index_version_that_is_left_is_scanned(world: World) -> None:
    await world.build(SSN_TEXT, status="failed")
    await add_chunks(world.session, await world.document(), ["Clean."], index_version="v2")
    await world.session.commit()
    assert await world.scan() == RescanOutcome.stored
    assert (await world.document()).restricted_from_ai
    assert (await world.finding()).match_count == 3


async def test_the_same_text_in_two_versions_counts_once(world: World) -> None:
    await world.build(SSN_TEXT, status="failed")
    await add_chunks(world.session, await world.document(), [SSN_TEXT], index_version="v2")
    await world.session.commit()
    assert await world.scan() == RescanOutcome.stored
    assert (await world.finding()).match_count == 3


@pytest.mark.parametrize(
    ("change", "queued"),
    [
        ({"status": "processing"}, 0),
        ({"status": "indexed"}, 1),
        ({"status": "quarantined"}, 1),
    ],
)
async def test_an_ingestion_wins(
    world: World, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], queued: int
) -> None:
    await world.build(SSN_TEXT, status="failed")
    _meanwhile(monkeypatch, lambda: world.set(**change))
    assert not await world.scan()
    assert not (await world.document()).restricted_from_ai
    assert await findings_of(world.session, world.document_id) == []
    assert await world.queued() == queued


async def test_a_changed_policy_wins(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    await world.build(SSN_TEXT, status="failed")

    async def milder() -> None:
        world.policy.action = "warn"
        await world.session.commit()

    _meanwhile(monkeypatch, milder)
    assert not await world.scan()
    assert not (await world.document()).restricted_from_ai
    assert await world.queued() == 1


@pytest.mark.parametrize("status", ["indexed", "failed"])
async def test_an_unfinished_scan_counts_as_failed(
    world: World, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    await world.build("Clean.", status=status, action="warn")
    unsure = Detection(
        detector_id=world.detector.id,
        kind=ContentDetectorKind.builtin_pii,
        version=1,
        count=0,
        band=ConfidenceBand.high,
        locations=(),
        error="timeout",
    )
    monkeypatch.setattr(data_scan, "detect", AsyncMock(return_value=[unsure]))
    run = await world.run()
    assert (run.status, run.documents_scanned, run.documents_failed) == ("completed", 1, 1)


def _meanwhile(monkeypatch: pytest.MonkeyPatch, change: Callable[[], Awaitable[Any]]) -> None:
    """Run ``change`` after a rescan judged the text and before it stores the result."""
    real = rescan.scan

    async def slow(*args: Any, **kwargs: Any) -> Any:
        result = await real(*args, **kwargs)
        await change()
        return result

    monkeypatch.setattr(rescan, "scan", slow)
