"""Builders of the data scan tests (1.9.0, R19-06)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import gate
from app.models.ai_content import ContentDetector, ContentFinding, DataScanPolicy
from app.models.document import Document, DocumentChunk


@pytest.fixture
def scan_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from app.core.config import settings

    gate.forget_all()
    monkeypatch.setattr(settings, "feature_enable_data_scan_policies_v2", True)
    yield
    gate.forget_all()


async def make_detector(
    session: AsyncSession, organization_id: UUID, kind: str = "builtin_pii", **values: Any
) -> ContentDetector:
    detector = ContentDetector(
        organization_id=organization_id,
        kind=kind,
        name=values.pop("name", f"{kind} {uuid4().hex[:6]}"),
        config=values.pop("config", {}),
        enabled=values.pop("enabled", True),
        version=1,
        **values,
    )
    session.add(detector)
    await session.flush()
    return detector


async def make_policy(
    session: AsyncSession,
    organization_id: UUID,
    detectors: list[ContentDetector],
    action: str,
    **values: Any,
) -> DataScanPolicy:
    fields = {
        "name": f"policy {uuid4().hex[:6]}",
        "enabled": True,
        "scope": "all",
        "collection_ids": [],
        "source_ids": [],
        "min_findings": 1,
        "min_confidence": "medium",
        "version": 1,
        **values,
    }
    policy = DataScanPolicy(
        organization_id=organization_id,
        detector_ids=[str(item.id) for item in detectors],
        action=action,
        **fields,
    )
    session.add(policy)
    await session.flush()
    return policy


async def add_chunks(
    session: AsyncSession, document: Document, texts: list[str], *, index_version: str = "v1"
) -> None:
    now = datetime.now(UTC)  # SQLite's own default counts in seconds
    session.add_all(
        DocumentChunk(
            document_id=document.id,
            chunk_index=number,
            page_number=number + 1,
            text=text,
            token_count=10,
            embedding_model="test",
            index_version=index_version,
            created_at=now,
        )
        for number, text in enumerate(texts)
    )
    await session.flush()


async def findings_of(session: AsyncSession, document_id: UUID) -> list[ContentFinding]:
    stmt = (
        select(ContentFinding)
        .where(ContentFinding.document_id == document_id)
        .execution_options(populate_existing=True)
    )
    return list((await session.execute(stmt)).scalars().all())


async def fresh_document(session: AsyncSession, document_id: UUID) -> Document:
    stmt = (
        select(Document).where(Document.id == document_id).execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one()
