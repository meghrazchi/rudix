"""Rescans on PostgreSQL: concurrent workers, locks, and concurrent starts (R19-06)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.ai_security import rescan
from app.core.config import settings
from app.domains.ai_security.repositories.findings import FindingFilters, FindingRepository
from app.models.ai_content import DataScanRun, RescanTrigger
from app.models.document import Document
from app.models.organization import Organization
from app.models.outbox import OutboxMessage
from tests.ai_content_support import SSN_TEXT
from tests.ai_scan_support import (  # noqa: F401  (fixture)
    add_chunks,
    findings_of,
    make_detector,
    make_policy,
    scan_on,
)
from tests.ai_security_support import make_document, make_org

pytestmark = pytest.mark.requires_postgres

Factory = async_sessionmaker[AsyncSession]
DOCUMENTS = 6


@pytest.fixture
async def world(pg_session_factory: Factory, scan_on: None) -> AsyncIterator[Any]:  # noqa: F811
    async with pg_session_factory() as session:
        org, user = await make_org(session)
        ids = []
        for _ in range(DOCUMENTS):
            document = await make_document(session, org, user)
            await add_chunks(session, document, ["Clean.", SSN_TEXT])
            ids.append(document.id)
        await make_policy(session, org.id, [await make_detector(session, org.id)], "warn")
        await session.commit()
    yield org.id, ids
    async with pg_session_factory() as session:
        await session.execute(delete(Organization).where(Organization.id == org.id))
        await session.commit()


async def _start(factory: Factory, org_id: UUID) -> UUID:
    async with factory() as session:
        run = await rescan.start_run(
            session,
            organization_id=org_id,
            user_id=None,
            trigger=RescanTrigger.policy_changed,
        )
        await session.commit()
        return run.id


async def test_doubled_tasks_scan_every_document_once(
    pg_session_factory: Factory, world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    org_id, ids = world
    monkeypatch.setattr(settings, "ai_security_rescan_batch_size", 2)
    run_id = await _start(pg_session_factory, org_id)
    seen: list[UUID] = []
    work = rescan.rescan_document

    async def counted(organization_id: UUID, document_id: UUID, **values: Any) -> bool:
        seen.append(document_id)
        return await work(organization_id, document_id, **values)

    monkeypatch.setattr(rescan, "rescan_document", counted)

    async def worker() -> None:
        for _ in range(DOCUMENTS):
            await rescan.run_batch(org_id, run_id, session_factory=pg_session_factory)

    await asyncio.gather(*(worker() for _ in range(3)))
    assert sorted(seen) == sorted(ids)
    async with pg_session_factory() as session:
        run = await session.get(DataScanRun, run_id)
        assert run is not None
        assert (run.status, run.documents_scanned) == ("completed", DOCUMENTS)
        for item in ids:
            (finding,) = await findings_of(session, item)
            assert finding.match_count == 3
        page = await FindingRepository().page(
            session,
            organization_id=org_id,
            filters=FindingFilters(over_shared=True),
            keyset=None,
            limit=50,
        )
        assert len(page) == DOCUMENTS


async def test_two_starts_at_once_make_one_run(pg_session_factory: Factory, world: Any) -> None:
    org_id, _ = world
    results = await asyncio.gather(
        *(_start(pg_session_factory, org_id) for _ in range(5)), return_exceptions=True
    )
    assert not [item for item in results if isinstance(item, IntegrityError)], results
    assert len({item for item in results if isinstance(item, UUID)}) == 1


async def test_two_scans_of_one_document_leave_one_finding(
    pg_session_factory: Factory, world: Any
) -> None:
    org_id, ids = world
    await asyncio.gather(
        *(
            rescan.rescan_document(org_id, ids[0], session_factory=pg_session_factory)
            for _ in range(5)
        )
    )
    async with pg_session_factory() as session:
        assert len(await findings_of(session, ids[0])) == 1


async def test_the_sweep_and_the_end_of_an_ingestion(
    pg_session_factory: Factory, world: Any
) -> None:
    org_id, ids = world
    for item in ids:
        await rescan.rescan_document(org_id, item, session_factory=pg_session_factory)
    swept = await rescan.refresh_over_shared(session_factory=pg_session_factory, start=uuid4())
    assert swept["documents"] >= DOCUMENTS
    async with pg_session_factory() as session:
        await rescan.settle_ingestion(
            session, organization_id=org_id, document_id=ids[0], scanned={"policies": "other"}
        )
        queued = select(OutboxMessage.id).where(
            OutboxMessage.organization_id == org_id,
            OutboxMessage.task_name == rescan.DOCUMENT_TASK,
        )
        assert len(list(await session.scalars(queued))) == 1
        await session.rollback()
        restricted = await session.scalars(
            update(Document)
            .where(Document.organization_id == org_id)
            .values(restricted_from_ai=True)
            .returning(Document.id)
        )
        assert len(list(restricted)) == DOCUMENTS
        await session.rollback()
        assert not list(
            await session.scalars(
                select(Document.id).where(
                    Document.organization_id == org_id, Document.restricted_from_ai.is_(True)
                )
            )
        )
