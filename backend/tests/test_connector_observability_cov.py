from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.connectors.audit import ConnectorAuditAction
from app.domains.connectors.services import platform_observability as mod
from app.domains.connectors.services.platform_observability import (
    ConnectorPlatformObservabilityService,
    ProviderHealthData,
)
from app.models.enums import ConnectorConnectionStatus, ConnectorSyncRunStatus
from app.models.organization import Organization

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


def _run(
    status: str,
    *,
    seen: int = 0,
    upserted: int = 0,
    deleted: int = 0,
    started: datetime | None = None,
    completed: datetime | None = None,
    error: Any = None,
) -> Any:
    return SimpleNamespace(
        status=status,
        items_seen=seen,
        items_upserted=upserted,
        items_deleted=deleted,
        started_at=started,
        completed_at=completed,
        error_details_json=error,
    )


def _data() -> ProviderHealthData:
    return ProviderHealthData(provider_key="notion", provider_display_name="Notion")


def test_add_run_classifies_statuses_latency_and_errors() -> None:
    data = _data()
    data.add_run(
        _run(
            ConnectorSyncRunStatus.completed.value,
            seen=5,
            upserted=2,
            deleted=1,
            started=NOW,
            completed=NOW + timedelta(seconds=2),
        )
    )
    data.add_run(
        _run(
            ConnectorSyncRunStatus.failed.value,
            started=NOW,
            completed=NOW + timedelta(seconds=4),
            error={"code": "rate_limit"},
        )
    )
    data.add_run(_run(ConnectorSyncRunStatus.failed.value, error={"code": "auth_error"}))
    data.add_run(_run(ConnectorSyncRunStatus.failed.value, error={"code": ""}))
    data.add_run(_run(ConnectorSyncRunStatus.cancelled.value, error="not-a-dict"))
    data.add_run(_run("running"))
    # negative duration is ignored for latency
    data.add_run(
        _run(
            ConnectorSyncRunStatus.completed.value,
            started=NOW,
            completed=NOW - timedelta(seconds=1),
        )
    )

    assert data.total_runs == 7
    assert (data.successful_runs, data.failed_runs, data.cancelled_runs, data.running_runs) == (
        2,
        3,
        1,
        1,
    )
    assert (data.items_seen, data.items_upserted, data.items_deleted) == (5, 2, 1)
    assert data.rate_limited_runs == 1 and data.auth_failed_runs == 1
    assert data.error_codes == {"rate_limit": 1, "auth_error": 1}
    assert data.run_latencies_ms == [2000.0, 4000.0]
    assert data.average_latency_ms() == 3000.0
    assert data.last_success_at == NOW + timedelta(seconds=2)
    assert data.last_failure_at == NOW + timedelta(seconds=4)


def test_audit_counts_map_to_counters() -> None:
    data = _data()
    data.add_audit_count(ConnectorAuditAction.sync_retry_scheduled.value, 2)
    data.add_audit_count(ConnectorAuditAction.sync_item_skipped.value, 3)
    data.add_audit_count(ConnectorAuditAction.ingestion_skipped.value, 4)
    data.add_audit_count(ConnectorAuditAction.ingestion_failed.value, 5)
    data.add_audit_count(ConnectorAuditAction.oauth_refresh_failed.value, 6)
    data.add_audit_count("unrelated.action", 99)
    assert (
        data.retry_events,
        data.skipped_items,
        data.ingestion_failures,
        data.token_refresh_failures,
    ) == (2, 7, 5, 6)
    data.add_document_counts(connector_documents=3, connector_files=2)
    data.add_reference_count(4)
    assert (data.connector_documents, data.connector_files, data.citation_usage) == (3, 2, 4)
    assert _data().average_latency_ms() is None


def test_health_status_precedence() -> None:
    conn = SimpleNamespace(status=ConnectorConnectionStatus.active.value, sync_jobs=[1, 2])
    revoked = SimpleNamespace(status=ConnectorConnectionStatus.revoked.value, sync_jobs=None)

    assert _data().health_status(platform_enabled=False) == "disabled"
    assert _data().health_status(platform_enabled=True) == "unknown"

    healthy = _data()
    healthy.add_connection(conn)  # type: ignore[arg-type]
    assert healthy.sync_job_count == 2
    assert healthy.health_status(platform_enabled=True) == "healthy"

    inactive = _data()
    inactive.add_connection(revoked)  # type: ignore[arg-type]
    assert inactive.sync_job_count == 0
    assert inactive.health_status(platform_enabled=True) == "degraded"

    failing = _data()
    failing.add_connection(conn)  # type: ignore[arg-type]
    failing.add_run(_run(ConnectorSyncRunStatus.failed.value))
    assert failing.health_status(platform_enabled=True) == "degraded"


def test_to_summary_reports_top_errors_and_status() -> None:
    data = _data()
    data.add_connection(SimpleNamespace(status="active", sync_jobs=[]))  # type: ignore[arg-type]
    for code, n in (("a", 3), ("b", 2), ("c", 1), ("d", 1), ("e", 1), ("f", 1)):
        for _ in range(n):
            data.add_run(_run(ConnectorSyncRunStatus.failed.value, error={"code": code}))
    summary = data.to_summary(platform_enabled=True)
    assert summary.provider_key == "notion" and summary.failed_runs == 9
    assert summary.health_status == "degraded"
    assert len(summary.top_error_codes) == 5
    assert (summary.top_error_codes[0].code, summary.top_error_codes[0].count) == ("a", 3)
    assert data.to_summary(platform_enabled=False).health_status == "disabled"


def test_totals_and_overall_status() -> None:
    svc = ConnectorPlatformObservabilityService()
    a, b = _data(), ProviderHealthData(provider_key="x", provider_display_name="X")
    a.add_connection(SimpleNamespace(status="active", sync_jobs=[1]))  # type: ignore[arg-type]
    b.add_connection(SimpleNamespace(status="active", sync_jobs=[1, 2]))  # type: ignore[arg-type]
    a.add_run(
        _run(
            ConnectorSyncRunStatus.completed.value,
            seen=1,
            started=NOW,
            completed=NOW + timedelta(seconds=1),
        )
    )
    b.add_run(
        _run(
            ConnectorSyncRunStatus.completed.value,
            seen=2,
            started=NOW,
            completed=NOW + timedelta(seconds=3),
        )
    )
    a.add_document_counts(connector_documents=2, connector_files=1)
    b.add_reference_count(5)
    totals = svc._build_totals({"notion": a, "x": b})
    assert totals.connection_count == 2 and totals.sync_job_count == 3
    assert totals.items_seen == 3 and totals.successful_runs == 2
    assert totals.connector_documents == 2 and totals.citation_usage == 5
    assert totals.avg_run_latency_ms == 2000.0
    assert svc._build_totals({}).avg_run_latency_ms is None

    assert svc._determine_overall_status(False, {"notion": a}) == "disabled"
    assert svc._determine_overall_status(True, {}) == "unknown"
    assert svc._determine_overall_status(True, {"notion": a, "x": b}) == "healthy"
    b.add_run(_run(ConnectorSyncRunStatus.failed.value))
    assert svc._determine_overall_status(True, {"notion": a, "x": b}) == "degraded"


def test_max_datetime() -> None:
    assert mod._max_datetime(None, NOW) == NOW
    assert mod._max_datetime(NOW, NOW - timedelta(days=1)) == NOW
    assert mod._max_datetime(NOW, NOW + timedelta(days=1)) == NOW + timedelta(days=1)


@pytest.mark.asyncio
async def test_snapshot_rejects_inverted_range_and_handles_empty_org(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = Organization(name="Obs", slug=f"obs-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.flush()
    svc = ConnectorPlatformObservabilityService()

    with pytest.raises(ValueError, match="from must be less than or equal to to"):
        await svc.build_health_snapshot(
            db_session,
            organization_id=org.id,
            from_date=date(2026, 3, 2),
            to_date=date(2026, 3, 1),
        )

    monkeypatch.setattr(mod, "is_connector_platform_enabled", lambda: True)
    snap = await svc.build_health_snapshot(
        db_session, organization_id=org.id, to_date=date(2026, 3, 31)
    )
    assert snap.range.from_date == date(2026, 3, 2) and snap.range.to_date == date(2026, 3, 31)
    assert snap.overall_status == "unknown" and snap.providers == []
    assert snap.totals.total_runs == 0 and snap.feature_enabled is True
    assert snap.rollout_stage == settings.connector_rollout_stage.value

    monkeypatch.setattr(mod, "is_connector_platform_enabled", lambda: False)
    disabled = await svc.build_health_snapshot(db_session, organization_id=org.id)
    assert disabled.overall_status == "disabled" and disabled.feature_enabled is False
