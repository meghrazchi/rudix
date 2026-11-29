"""Coverage round 2: single-item diff of the connector sync differ."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.services.sync_engine import ConnectorSyncEngine
from app.models.connector import ExternalItem
from app.models.connector_source import SourceDocument
from tests.test_connector_sync_f240 import HASH_A, HASH_B, _create_sync_context, _norm_item

pytestmark = pytest.mark.asyncio


async def test_unchanged_item_is_only_reprocessed_until_its_document_exists(
    db_session: AsyncSession,
) -> None:
    engine = ConnectorSyncEngine()
    ctx = await _create_sync_context(db_session)
    job = await engine.create_sync_job(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, name="j"
    )
    run = await engine.trigger_manual_sync(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, job_id=job.id
    )
    item = _norm_item(ctx.org_id, ctx.connection.id, content_hash=HASH_A)
    differ = engine.differ

    # new item: written and reported as changed
    assert await differ.upsert_item_if_changed(db_session, run, item) is True
    stored = (
        await db_session.execute(
            select(ExternalItem).where(
                ExternalItem.organization_id == ctx.org_id,
                ExternalItem.provider_item_id == item.provider_item_id,
            )
        )
    ).scalar_one()
    assert stored.content_hash == HASH_A

    # same hash, no SourceDocument yet: still handed to ingestion, version refreshed
    run.sync_version = 99
    assert await differ.upsert_item_if_changed(db_session, run, item) is True
    assert stored.sync_version == 99

    # same hash with a SourceDocument: nothing to do
    db_session.add(
        SourceDocument(
            organization_id=ctx.org_id,
            external_item_id=stored.id,
            document_id=uuid4(),
            content_hash=HASH_A,
            sync_version=1,
        )
    )
    await db_session.flush()
    assert await differ.upsert_item_if_changed(db_session, run, item) is False

    # a different hash is a change again
    changed = _norm_item(ctx.org_id, ctx.connection.id, content_hash=HASH_B)
    assert await differ.upsert_item_if_changed(db_session, run, changed) is True
    await db_session.refresh(stored)
    assert stored.content_hash == HASH_B


async def test_same_provider_item_in_another_organization_is_independent(
    db_session: AsyncSession,
) -> None:
    engine = ConnectorSyncEngine()
    ctx_a = await _create_sync_context(db_session)
    ctx_b = await _create_sync_context(db_session)
    runs = []
    for ctx in (ctx_a, ctx_b):
        job = await engine.create_sync_job(
            db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, name="j"
        )
        runs.append(
            await engine.trigger_manual_sync(
                db_session,
                organization_id=ctx.org_id,
                connection_id=ctx.connection.id,
                job_id=job.id,
            )
        )
    for ctx, run in zip((ctx_a, ctx_b), runs, strict=True):
        item = _norm_item(ctx.org_id, ctx.connection.id, content_hash=HASH_A)
        assert await engine.differ.upsert_item_if_changed(db_session, run, item) is True
    rows = (
        (
            await db_session.execute(
                select(ExternalItem).where(ExternalItem.provider_item_id == "item-1")
            )
        )
        .scalars()
        .all()
    )
    assert {row.organization_id for row in rows} == {ctx_a.org_id, ctx_b.org_id}
