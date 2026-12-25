"""Row-level security of every AI Protect table for a role that cannot bypass it (1.9.0)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_activity import AiSecurityEngineState, OrgAiSecuritySettings
from app.models.ai_content import (
    ContentDetector,
    ContentFinding,
    DataScanPolicy,
    DataScanRun,
)
from app.models.ai_security import (
    AiSecurityIssue,
    AiSecurityIssueEvent,
    AiSecurityIssueNote,
    AiSecurityPolicy,
)
from app.models.ai_security_stats import AiSecurityDailyStat
from app.models.data_scope import DataScopeMetadataRule
from app.models.metadata import MetadataField
from tests.ai_security_support import make_collection, make_document, make_label, make_org
from tests.conftest import RlsProbe

pytestmark = [pytest.mark.requires_postgres, pytest.mark.isolation]

# ``ai_activity_events`` and its partitions: tests/test_ai_activity_pg_r19_02.py.
TABLES = (
    "data_scope_labels",
    "data_scope_assignments",
    "data_scope_metadata_rules",
    "ai_security_engine_state",
    "org_ai_security_settings",
    "ai_security_policies",
    "ai_security_issues",
    "ai_security_issue_events",
    "ai_security_issue_notes",
    "content_detectors",
    "data_scan_policies",
    "content_findings",
    "data_scan_runs",
    "ai_security_daily_stats",
)


async def _fill(session: AsyncSession) -> UUID:
    """One row in every table for a new organization."""
    org, user = await make_org(session)
    document = await make_document(session, org, user)
    collection = await make_collection(session, org, user, [document])
    label = await make_label(session, org, "acme", collections=[collection])
    field = MetadataField(
        organization_id=org.id, name="customer", display_name="Customer", field_type="multi_select"
    )
    now = datetime.now(UTC)
    issue = AiSecurityIssue(
        organization_id=org.id,
        policy_version=1,
        detector="broad_sharing",
        threat_type="broad_sharing",
        severity="high",
        correlation_key="session:x",
        title="Title",
        first_seen_at=now,
        last_seen_at=now,
        last_event_sequence=1,
    )
    session.add_all([field, issue])
    await session.flush()
    session.add_all(
        [
            DataScopeMetadataRule(
                organization_id=org.id, label_id=label.id, field_id=field.id, match_value="acme"
            ),
            AiSecurityEngineState(organization_id=org.id),
            OrgAiSecuritySettings(organization_id=org.id, event_retention_days=30),
            AiSecurityPolicy(
                organization_id=org.id, name="p", detector="broad_sharing", severity="low"
            ),
            AiSecurityIssueEvent(
                organization_id=org.id,
                issue_id=issue.id,
                event_id=uuid4(),
                event_sequence=1,
                event_occurred_at=now,
            ),
            AiSecurityIssueNote(organization_id=org.id, issue_id=issue.id, body="note"),
        ]
    )
    detector = ContentDetector(organization_id=org.id, name="d", kind="keywords", config={})
    session.add(detector)
    await session.flush()
    session.add_all(
        [
            DataScanPolicy(
                organization_id=org.id,
                name="p",
                detector_ids=[str(detector.id)],
                action="warn",
            ),
            ContentFinding(
                organization_id=org.id,
                document_id=document.id,
                detector_id=detector.id,
                detector_version=1,
                match_count=1,
                confidence="high",
                first_seen_at=now,
                last_seen_at=now,
            ),
            DataScanRun(
                organization_id=org.id, trigger="manual", idempotency_key="r", next_batch_at=now
            ),
            AiSecurityDailyStat(
                organization_id=org.id,
                day=now.date(),
                metric="engine_active",
                slot="engine_active:::::",
                count=1,
            ),
        ]
    )
    await session.flush()
    return org.id


async def test_every_table_shows_only_the_own_organization(rls_probe_session: RlsProbe) -> None:
    session = rls_probe_session.session
    mine, theirs = await _fill(session), await _fill(session)
    await rls_probe_session.become_probe(organization_id=mine, mode="strict")
    for table in TABLES:
        rows = await session.execute(text(f"SELECT organization_id FROM {table}"))
        assert set(rows.scalars().all()) == {mine}, table
    with pytest.raises(DBAPIError, match="row-level security"):
        async with session.begin_nested():
            session.add(
                AiSecurityPolicy(
                    organization_id=theirs, name="q", detector="broad_sharing", severity="low"
                )
            )
            await session.flush()


async def test_without_a_tenant_nothing_is_visible(rls_probe_session: RlsProbe) -> None:
    session = rls_probe_session.session
    await _fill(session)
    await rls_probe_session.become_probe(organization_id=None, mode="strict")
    for table in TABLES:
        assert (await session.execute(text(f"SELECT organization_id FROM {table}"))).all() == []
