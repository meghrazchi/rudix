# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.interfaces.http import observability as obs
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog, UsageEvent

pytest_plugins = ["tests.cov_http3_support"]


def _window() -> tuple[datetime, datetime]:
    now = datetime.now(tz=UTC)
    return now - timedelta(hours=1), now + timedelta(hours=1)


def test_date_range_rejects_inverted_and_oversized_windows() -> None:
    with pytest.raises(HTTPException) as inverted:
        obs._resolve_date_range(date(2025, 2, 2), date(2025, 2, 1))
    assert inverted.value.status_code == 400
    assert inverted.value.detail == "from must be less than or equal to to"
    with pytest.raises(HTTPException) as oversized:
        obs._resolve_date_range(date(2024, 1, 1), date(2025, 1, 1))
    assert oversized.value.status_code == 400
    assert oversized.value.detail == f"Date range exceeds maximum of {obs._MAX_RANGE_DAYS} days"
    assert obs._resolve_date_range(date(2025, 2, 1), date(2025, 2, 2)) == (
        date(2025, 2, 1),
        date(2025, 2, 2),
    )


def test_metadata_helpers() -> None:
    assert obs._extract_float({"a": "x", "b": float("nan"), "c": 4}, "a", "b", "c") == 4.0
    assert obs._extract_float({}, "a") is None
    assert obs._percentile([], 0.95) is None
    assert obs._percentile([10.0], 0.95) == 10.0
    assert obs._percentile([10.0, 20.0], 0.5) == pytest.approx(15.0)
    assert obs._has_llm_error({"error": "boom"}) is True
    assert obs._has_llm_error({"error": False, "status": "ok"}) is False
    assert obs._has_llm_error({"error": ""}) is False
    assert obs._has_llm_error({"status": "FAILED"}) is True
    assert obs._has_llm_error({"status": 500}) is False


@pytest.mark.asyncio
async def test_llm_metrics_count_errors_per_model(db_session: AsyncSession) -> None:
    user, org, _ = await seed_principal(db_session, OrganizationRole.admin)
    for model, meta in (
        ("gpt-a", {"latency_ms": 100}),
        ("gpt-a", {"error": "timeout", "answer_latency_ms": 300}),
        ("gpt-b", {"status": "failed"}),
        ("gpt-b", {"duration_ms": -5}),
    ):
        db_session.add(
            UsageEvent(
                organization_id=org.id,
                user_id=user.id,
                event_type="chat.answer",
                model_name=model,
                metadata_json=meta,
            )
        )
    await db_session.commit()
    start, end = _window()
    metrics = await obs._build_llm_metrics(
        db_session, organization_id=org.id, from_dt=start, to_dt=end
    )
    assert (metrics.total_events, metrics.failed_events) == (4, 2)
    assert metrics.error_rate == 0.5
    assert metrics.avg_latency_ms == pytest.approx(200.0)
    by_model = {m.model_name: (m.event_count, m.error_count) for m in metrics.top_models}
    assert by_model == {"gpt-a": (2, 1), "gpt-b": (2, 1)}
    assert metrics.telemetry_missing is False


@pytest.mark.asyncio
async def test_indexing_metrics_classify_pipeline_statuses(db_session: AsyncSession) -> None:
    user, org, _ = await seed_principal(db_session, OrganizationRole.admin)
    for status in ("completed", "FAILED", "running", "mystery", None):
        meta = {} if status is None else {"status": status}
        db_session.add(
            UsageEvent(
                organization_id=org.id,
                user_id=user.id,
                event_type="pipeline.document",
                metadata_json=meta,
            )
        )
    await db_session.commit()
    start, end = _window()
    metrics = await obs._build_indexing_metrics(
        db_session, organization_id=org.id, from_dt=start, to_dt=end
    )
    assert metrics.total_jobs == 5
    assert metrics.succeeded_jobs == 3  # completed + unknown status + missing status
    assert metrics.failed_jobs == 1
    assert metrics.success_rate == pytest.approx(0.6)


@pytest.mark.asyncio
async def test_api_metrics_use_audit_results_and_latency(db_session: AsyncSession) -> None:
    user, org, _ = await seed_principal(db_session, OrganizationRole.admin)
    for meta in ({"result": "FAILED", "latency_ms": 50}, {"result": "ok", "duration_ms": 150}):
        db_session.add(
            AuditLog(
                organization_id=org.id,
                user_id=user.id,
                action="x.y",
                resource_type="thing",
                metadata_json=meta,
            )
        )
    await db_session.commit()
    start, end = _window()
    metrics = await obs._build_api_metrics(
        db_session, organization_id=org.id, from_dt=start, to_dt=end
    )
    assert (metrics.total_requests, metrics.failed_requests) == (2, 1)
    assert metrics.error_rate == 0.5
    assert metrics.avg_latency_ms == pytest.approx(100.0)
    assert metrics.p95_latency_ms == pytest.approx(145.0)
