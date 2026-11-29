"""Coverage round 2: usage adoption role filters, empty cohorts and citation-derived usage."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from test_conflict_detection_f335 import _seed_connector_document
from test_usage_adoption_f353 import (
    _ask_question,
    _chat_session,
    _make_org,
    _make_user,
    _usage_event,
)

from app.domains.admin.services import usage_adoption_service as mod
from app.domains.admin.services.usage_adoption_service import (
    UsageAdoptionFilters,
    UsageAdoptionService,
)
from app.models.citation import Citation
from app.models.collection import Collection, CollectionDocument
from app.models.connector_source import SourceDocument
from app.models.document import DocumentChunk

svc = UsageAdoptionService()


def test_range_swap_and_bucket_fallthrough() -> None:
    start, end = mod._resolve_range(date(2026, 2, 10), date(2026, 2, 1))
    assert (start, end) == (date(2026, 2, 1), date(2026, 2, 10))
    assert mod._bucket_label(0) == "0"
    assert mod._bucket_label(3) == "1-4"
    assert mod._bucket_label(250) == "100+"
    assert mod._bucket_label(-1) == "0"  # outside every bucket


@pytest.mark.asyncio
async def test_empty_organization_and_unmatched_role_return_empty_results(
    db_session: AsyncSession,
) -> None:
    org = await _make_org(db_session)
    empty = UsageAdoptionFilters()
    assert (
        await svc._role_adoption_comparison(
            db_session, org.id, datetime.now(UTC) - timedelta(days=1), datetime.now(UTC)
        )
        == []
    )
    assert await svc._build_user_rows(db_session, org.id, empty) == []
    assert await svc._onboarding_completion_rate(db_session, org.id, None) is None

    steps = await svc.get_activation_funnel(
        db_session, organization_id=org.id, filters=UsageAdoptionFilters(role="viewer")
    )
    assert [s.step for s in steps][:2] == ["signed_up", "joined_organization"]
    assert {s.users_reached for s in steps} == {0}


@pytest.mark.asyncio
async def test_role_filtered_reports_use_member_activity_and_citations(
    db_session: AsyncSession,
) -> None:
    org = await _make_org(db_session)
    admin = await _make_user(db_session, org, role="admin")
    member = await _make_user(db_session, org, role="member")
    idle = await _make_user(db_session, org, role="member")

    _connection, item, document = await _seed_connector_document(db_session, org_id=org.id)
    document.uploaded_by_user_id = member.id
    db_session.add(
        SourceDocument(
            organization_id=org.id,
            external_item_id=item.id,
            document_id=document.id,
            content_hash="a" * 64,
            sync_version=1,
        )
    )
    collection = Collection(organization_id=org.id, name="C", access_policy="org_wide")
    db_session.add(collection)
    await db_session.flush()
    db_session.add(CollectionDocument(collection_id=collection.id, document_id=document.id))
    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=0,
        text="t",
        token_count=1,
        embedding_model="m",
    )
    db_session.add(chunk)
    await db_session.flush()
    session = await _chat_session(db_session, org, member)
    message = await _ask_question(db_session, session)
    db_session.add(
        Citation(
            chat_message_id=message.id, document_id=document.id, chunk_id=chunk.id, text_snippet="s"
        )
    )
    now = datetime.now(UTC)
    for event_type, offset in (
        ("analytics.v1.activation.first_question", 0),
        ("analytics.v1.feature.chat.citation_opened", 2),
        ("analytics.v1.feature.search.filter_used", 0),
    ):
        db_session.add(
            _usage_event(org, member, event_type, created_at=now - timedelta(days=offset))
        )
    await db_session.commit()

    member_only = UsageAdoptionFilters(role="member")
    summary = await svc.get_summary(db_session, organization_id=org.id, filters=member_only)
    assert summary.collections_used == 1 and summary.connectors_used == 1
    everyone = await svc.get_summary(
        db_session, organization_id=org.id, filters=UsageAdoptionFilters()
    )
    assert everyone.collections_used == 1 and everyone.connectors_used == 1
    admin_only = await svc.get_summary(
        db_session, organization_id=org.id, filters=UsageAdoptionFilters(role="admin")
    )
    assert admin_only.collections_used == 0 and admin_only.connectors_used == 0

    charts = await svc.get_charts(db_session, organization_id=org.id, filters=member_only)
    assert charts.active_users_series
    assert charts.feature_usage.get("search") == 1
    assert charts.questions_per_user
    assert any(r.role == "member" for r in charts.role_adoption_comparison)

    funnel = await svc.get_activation_funnel(
        db_session,
        organization_id=org.id,
        filters=UsageAdoptionFilters(role="member", from_date=date(2000, 1, 1)),
    )
    reached = {s.step: s.users_reached for s in funnel}
    assert reached["signed_up"] == 2  # member + idle, never the admin
    assert reached["asked_first_question"] == 1

    rows = await svc.list_users(db_session, organization_id=org.id, filters=UsageAdoptionFilters())
    status_by_user = {r.user_id: r.onboarding_status for r in rows.rows}
    assert status_by_user[str(member.id)] == "in_progress"
    assert status_by_user[str(idle.id)] == "not_started"
    assert status_by_user[str(admin.id)] == "not_started"
