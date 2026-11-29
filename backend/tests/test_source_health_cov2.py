"""Coverage round 2: source health charts, row building, filters and error detail."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from test_source_health_f352 import _doc, _make_org_user

from app.domains.admin.schemas.source_health import SourceHealthRow
from app.domains.admin.services.source_health_service import (
    SourceHealthFilters,
    SourceHealthService,
    _freshness,
    _needs_review,
    _truncate,
)
from app.models.collection import Collection, CollectionDocument
from app.models.connector import ConnectorConnection, ConnectorProvider, ExternalItem
from app.models.connector_source import SourceDocument
from app.models.connector_sync import ConnectorSyncJob, ConnectorSyncRun
from app.models.document import DocumentChunk
from app.models.enums import (
    ConnectorAuthType,
    ConnectorConnectionStatus,
    DocumentIngestionSource,
    DocumentStatus,
    ExternalItemType,
    ExternalItemVisibility,
)
from app.models.pipeline import PipelineRun
from app.models.user import User

TODAY = datetime.now(tz=UTC).date()
YESTERDAY = TODAY - timedelta(days=1)


def test_freshness_expired_and_stale_by_review_or_trust_status() -> None:
    assert (
        _freshness(trust_status="expired", review_status=None, expiry_date=None, today=TODAY)
        == "expired"
    )
    assert (
        _freshness(trust_status=None, review_status="expired", expiry_date=None, today=TODAY)
        == "expired"
    )
    assert (
        _freshness(trust_status=None, review_status="stale", expiry_date=None, today=TODAY)
        == "stale"
    )
    assert _needs_review(review_status="needs_review", review_due_date=None, today=TODAY)
    assert not _needs_review(review_status="current", review_due_date=None, today=TODAY)


def test_truncate_handles_none_short_and_long_text() -> None:
    assert _truncate(None) is None
    assert _truncate("short") == "short"
    long = "x" * 600
    out = _truncate(long)
    assert out is not None and len(out) == 500 and out.endswith("…")


def _row(**kw: object) -> SourceHealthRow:
    base: dict[str, object] = {
        "source_type": "file",
        "source_id": "1",
        "source_name": "Alpha",
        "status": "indexed",
        "freshness": "fresh",
    }
    base.update(kw)
    return SourceHealthRow(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("filters", "row", "expected"),
    [
        (SourceHealthFilters(source_type="collection"), {}, False),
        (SourceHealthFilters(status="failed"), {}, False),
        (SourceHealthFilters(collection_id="c1"), {"collection_id": "c2"}, False),
        (SourceHealthFilters(owner_id="o1"), {"owner_id": "o2"}, False),
        (SourceHealthFilters(freshness="stale"), {}, False),
        (SourceHealthFilters(review_status="needs_review"), {}, False),
        (SourceHealthFilters(ocr_quality="low"), {}, False),
        (SourceHealthFilters(missing_metadata=True), {}, False),
        (SourceHealthFilters(graph_indexed="yes"), {"graph_indexed": "pending"}, False),
        (SourceHealthFilters(graph_indexed="yes"), {"graph_indexed": "completed"}, True),
        (SourceHealthFilters(graph_indexed="no"), {"graph_indexed": "completed"}, False),
        (SourceHealthFilters(graph_indexed="no"), {"graph_indexed": None}, True),
        (SourceHealthFilters(graph_indexed="failed"), {"graph_indexed": "completed"}, False),
        (SourceHealthFilters(graph_indexed="failed"), {"graph_indexed": "failed"}, True),
        (SourceHealthFilters(q="  zzz "), {}, False),
        (SourceHealthFilters(q="  alp "), {}, True),
        (SourceHealthFilters(q="   "), {}, True),
    ],
)
def test_row_matches_filters(filters: SourceHealthFilters, row: dict, expected: bool) -> None:
    assert SourceHealthService()._row_matches(_row(**row), filters) is expected


async def _seed(db: AsyncSession) -> dict:
    org = await _make_org_user(db)
    org_id, user_id = org["org_id"], org["user_id"]
    member = await db.get(User, user_id)
    assert member is not None
    member.organization_id = org_id  # owner names are resolved within the organization
    await db.flush()
    other = await _make_org_user(db)

    live = Collection(
        organization_id=org_id,
        owner_id=user_id,
        name="Live",
        review_status="stale",
        review_due_date=YESTERDAY,
        review_owner_id=user_id,
    )
    expired = Collection(
        organization_id=org_id, name="Expired", expiry_date=YESTERDAY, review_status="current"
    )
    archived = Collection(organization_id=org_id, name="Old", is_archived=True)
    degraded = Collection(organization_id=org_id, name="Degraded")
    pending = Collection(organization_id=org_id, name="Pending")
    foreign = Collection(organization_id=other["org_id"], name="Foreign")
    db.add_all([live, expired, archived, degraded, pending, foreign])
    await db.flush()

    stale_doc = _doc(
        org_id,
        filename="stale.pdf",
        trust_status="stale",
        review_status="needs_review",
        ocr_quality_status="low",
        quality_state="deprecated",
        error_message="E" * 700,
    )
    stale_doc.uploaded_by_user_id = user_id
    stale_doc.graph_extraction_status = "completed"
    failed_doc = _doc(org_id, filename="failed.pdf", status=DocumentStatus.failed.value)
    pending_doc = _doc(org_id, filename="pending.pdf", status=DocumentStatus.pending_scan.value)
    connector_doc = _doc(
        org_id,
        filename="conn.pdf",
        ingestion_source=DocumentIngestionSource.connector.value,
        review_due_date=YESTERDAY,
        expiry_date=YESTERDAY,
    )
    unowned = _doc(org_id, filename="unowned.pdf", review_status="needs_review")
    foreign_doc = _doc(other["org_id"], filename="foreign.pdf", trust_status="stale")
    db.add_all([stale_doc, failed_doc, pending_doc, connector_doc, unowned, foreign_doc])
    await db.flush()
    for document in (stale_doc, failed_doc):
        document.review_owner_id = user_id if document is stale_doc else None
    await db.flush()

    db.add_all(
        [
            CollectionDocument(collection_id=live.id, document_id=stale_doc.id),
            CollectionDocument(collection_id=archived.id, document_id=stale_doc.id),
            CollectionDocument(collection_id=degraded.id, document_id=failed_doc.id),
            CollectionDocument(collection_id=pending.id, document_id=pending_doc.id),
        ]
    )
    db.add(
        DocumentChunk(
            document_id=stale_doc.id,
            chunk_index=0,
            text="t",
            token_count=1,
            embedding_model="m",
            chunk_type="table",
            page_number=3,
            table_metadata={"is_valid": False, "confidence": 0.1},
        )
    )
    db.add(
        PipelineRun(
            organization_id=org_id,
            pipeline_type="document.process",
            status="completed",
            document_id=stale_doc.id,
            completed_at=datetime.now(UTC),
        )
    )
    db.add(
        PipelineRun(
            organization_id=org_id,
            pipeline_type="document.process",
            status="failed",
            document_id=failed_doc.id,
        )
    )

    provider = ConnectorProvider(
        key=f"sh_{uuid4().hex[:6]}",
        display_name="SH",
        auth_type=ConnectorAuthType.api_token.value,
        capabilities_json=[],
        config_schema_json={},
        rate_limits_json=[],
        export_formats_json=[],
        is_enabled=True,
    )
    db.add(provider)
    await db.flush()
    never = ConnectorConnection(
        organization_id=org_id,
        provider_id=provider.id,
        display_name="Never synced",
        status=ConnectorConnectionStatus.active.value,
        auth_config_json={},
    )
    synced = ConnectorConnection(
        organization_id=org_id,
        provider_id=provider.id,
        display_name="Synced",
        status=ConnectorConnectionStatus.active.value,
        auth_config_json={},
    )
    fallback = ConnectorConnection(
        organization_id=org_id,
        provider_id=provider.id,
        display_name="Fallback",
        status=ConnectorConnectionStatus.active.value,
        auth_config_json={},
        last_sync_at=datetime.now(UTC) - timedelta(days=9),
    )
    db.add_all([never, synced, fallback])
    await db.flush()
    job = ConnectorSyncJob(
        organization_id=org_id, connection_id=synced.id, name="j", status="active"
    )
    db.add(job)
    await db.flush()
    db.add(
        ConnectorSyncRun(
            organization_id=org_id,
            sync_job_id=job.id,
            connection_id=synced.id,
            status="completed",
            sync_version=1,
            completed_at=datetime.now(UTC) - timedelta(days=2),
        )
    )
    item = ExternalItem(
        organization_id=org_id,
        connection_id=synced.id,
        provider_item_id="p1",
        item_type=ExternalItemType.cloud_file.value,
        title="T",
        source_url="https://x.example/1",
        content_hash="a" * 64,
        source_updated_at=datetime.now(UTC),
        sync_version=1,
        visibility=ExternalItemVisibility.org_wide.value,
        metadata_json={},
        permissions_json={},
    )
    db.add(item)
    await db.flush()
    db.add(
        SourceDocument(
            organization_id=org_id,
            external_item_id=item.id,
            document_id=connector_doc.id,
            content_hash="a" * 64,
            sync_version=1,
        )
    )
    await db.flush()
    return {
        "org_id": org_id,
        "user_id": user_id,
        "other_org_id": other["org_id"],
        "live": live,
        "stale_doc": stale_doc,
        "connector_doc": connector_doc,
        "failed_doc": failed_doc,
        "foreign_doc": foreign_doc,
    }


@pytest.mark.asyncio
async def test_summary_and_charts_over_mixed_sources(db_session: AsyncSession) -> None:
    seeded = await _seed(db_session)
    svc = SourceHealthService()
    org_id = seeded["org_id"]

    summary = await svc.get_summary(db_session, organization_id=org_id)
    assert summary.total_sources == 5 + 5  # documents + collections
    assert summary.failed_indexing == 1 and summary.pending == 1
    assert summary.table_extraction_warnings == 1
    # collections contribute: Live is stale + overdue, Expired is expired
    assert summary.stale >= 2 and summary.expired >= 2
    assert summary.needs_review >= 4

    charts = await svc.get_charts(db_session, organization_id=org_id)
    statuses = {s.status: s.count for s in charts.status_distribution}
    assert statuses[DocumentStatus.indexed.value] == 3 and statuses["failed"] == 1
    assert len(charts.indexing_failures) == 30
    assert sum(p.failed_count for p in charts.indexing_failures) == 1
    assert [c.collection_name for c in charts.stale_by_collection][:1] == ["Live"]
    assert {o.ocr_quality_status: o.count for o in charts.ocr_quality_distribution} == {"low": 1}
    owners = {o.owner_name: o.needs_review_count for o in charts.review_needs_by_owner}
    assert owners["Unassigned"] >= 2 and "SH User" in owners
    freshness = {c.connector_name: c for c in charts.connector_freshness}
    assert freshness["Synced"].days_since_last_sync == 2
    assert freshness["Fallback"].days_since_last_sync == 9
    assert freshness["Never synced"].days_since_last_sync is None
    # Connections never synced sort first (largest "age").
    assert charts.connector_freshness[0].connector_name == "Never synced"

    other = await svc.get_charts(db_session, organization_id=seeded["other_org_id"])
    assert other.connector_freshness == [] and other.stale_by_collection == []
    assert [c.status for c in other.status_distribution] == ["indexed"]


@pytest.mark.asyncio
async def test_list_sources_rows_filters_and_csv(db_session: AsyncSession) -> None:
    seeded = await _seed(db_session)
    svc = SourceHealthService()
    org_id = seeded["org_id"]

    listing = await svc.list_sources(
        db_session, organization_id=org_id, filters=SourceHealthFilters(), page=1, page_size=100
    )
    by_name = {r.source_name: r for r in listing.rows}
    assert listing.total == 10 and "foreign.pdf" not in by_name and "Foreign" not in by_name
    assert [r.source_name.lower() for r in listing.rows] == sorted(
        r.source_name.lower() for r in listing.rows
    )

    stale = by_name["stale.pdf"]
    assert stale.collection_name in {"Live", "Old"}
    assert stale.owner_name == "SH User" and stale.freshness == "stale"
    assert stale.error_message is not None and len(stale.error_message) == 500
    assert {"reindex", "ocr_retry", "view_error"} <= set(stale.available_actions)
    assert stale.last_indexed_at is not None and stale.graph_indexed == "completed"

    conn = by_name["conn.pdf"]
    assert conn.source_type == "connector" and conn.connector_name == "Synced"
    assert conn.freshness == "expired"

    assert by_name["Old"].status == "archived"
    assert by_name["Degraded"].status == "degraded"
    assert by_name["Pending"].status == "pending"
    assert by_name["Live"].status == "healthy" and by_name["Live"].owner_name == "SH User"
    assert by_name["Live"].available_actions[-1] == "open_collection"

    only_collections = await svc.list_sources(
        db_session,
        organization_id=org_id,
        filters=SourceHealthFilters(source_type="collection"),
    )
    assert only_collections.total == 5
    only_files = await svc.list_sources(
        db_session, organization_id=org_id, filters=SourceHealthFilters(source_type="file")
    )
    assert all(r.source_type == "file" for r in only_files.rows)
    paged = await svc.list_sources(
        db_session, organization_id=org_id, filters=SourceHealthFilters(), page=2, page_size=4
    )
    assert len(paged.rows) == 4 and paged.total == 10

    csv_text = await svc.build_export_csv(
        db_session, organization_id=org_id, filters=SourceHealthFilters(q="stale")
    )
    lines = csv_text.strip().splitlines()
    assert lines[0].startswith("source_type,source_name,collection,owner")
    assert len(lines) == 2 and lines[1].startswith("file,stale.pdf,")


@pytest.mark.asyncio
async def test_error_detail_for_collections_documents_and_foreign_ids(
    db_session: AsyncSession,
) -> None:
    seeded = await _seed(db_session)
    svc = SourceHealthService()
    org_id = seeded["org_id"]

    detail = await svc.get_error_detail(
        db_session, organization_id=org_id, source_type="collection", source_id=seeded["live"].id
    )
    assert detail is not None and detail.status == "active" and detail.source_name == "Live"
    assert (
        await svc.get_error_detail(
            db_session,
            organization_id=seeded["other_org_id"],
            source_type="collection",
            source_id=seeded["live"].id,
        )
        is None
    )
    assert (
        await svc.get_error_detail(
            db_session, organization_id=org_id, source_type="collection", source_id=uuid4()
        )
        is None
    )

    stale_doc = seeded["stale_doc"]
    stale_doc.extraction_snapshot = {"warnings": ["w1", 2]}
    await db_session.flush()
    doc_detail = await svc.get_error_detail(
        db_session, organization_id=org_id, source_type="file", source_id=stale_doc.id
    )
    assert doc_detail is not None and doc_detail.source_type == "file"
    assert doc_detail.extraction_warnings == ["w1", "2"]
    assert doc_detail.table_warnings[0].page_number == 3
    assert doc_detail.table_warnings[0].confidence == 0.1

    conn_detail = await svc.get_error_detail(
        db_session,
        organization_id=org_id,
        source_type="connector",
        source_id=seeded["connector_doc"].id,
    )
    assert conn_detail is not None and conn_detail.source_type == "connector"
    assert conn_detail.extraction_warnings == []
    assert (
        await svc.get_error_detail(
            db_session,
            organization_id=org_id,
            source_type="file",
            source_id=seeded["foreign_doc"].id,
        )
        is None
    )
