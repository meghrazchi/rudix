# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.interfaces.http import admin
from app.models.enums import OrganizationRole
from app.models.usage import UsageEvent

pytest_plugins = ["tests.cov_http3_support"]


def _event(event_type: str, **kw: object) -> UsageEvent:
    meta = kw.pop("metadata", {})
    return UsageEvent(
        organization_id=uuid4(),
        user_id=kw.pop("user_id", None),
        event_type=event_type,
        input_tokens=kw.pop("input_tokens", 0),
        output_tokens=kw.pop("output_tokens", 0),
        cost_usd=kw.pop("cost_usd", None),
        metadata_json=meta,
    )


def test_metadata_extractors() -> None:
    assert admin._extract_numeric({"a": float("nan"), "b": 3}, ("a", "b")) == 3.0
    assert admin._extract_numeric({"a": "x"}, ("a",)) is None
    assert admin._extract_text({"k": "  hi  "}, "k") == "hi"
    assert admin._extract_text({"k": "   "}, "k") is None
    assert admin._metadata_text_value({"a": " ", "b": 7}, "a", "b") == "7"
    assert admin._metadata_text_value({"a": float("nan")}, "a") is None
    assert admin._metadata_status_code({"status_code": 404}) == 404
    assert admin._metadata_status_code({"http_status": 201.0}) == 201
    assert admin._metadata_status_code({"statusCode": " 503 "}) == 503
    assert admin._metadata_status_code({"status_code": "abc"}) is None
    assert admin._normalized_uuid_text("not-a-uuid") is None
    assert admin._normalized_uuid_text(None) is None
    some = uuid4()
    assert admin._normalized_uuid_text(str(some).upper()) == str(some)


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"status_code": 200}, "success"),
        ({"status_code": 302}, "success"),
        ({"status_code": 500}, "failure"),
        ({"status_code": 100, "result": "ok"}, "success"),
        ({"result": "DENIED"}, "failure"),
        ({"outcome": "Completed"}, "success"),
        ({"result": "weird"}, "unknown"),
        ({}, "unknown"),
    ],
)
def test_audit_result_from_metadata(metadata: dict[str, object], expected: str) -> None:
    assert admin._audit_result_from_metadata(metadata) == expected


def test_latency_score_and_buckets() -> None:
    assert admin._latency_score_from_average(None) is None
    assert admin._latency_score_from_average(0) == 100.0
    assert admin._latency_score_from_average(6000) == 0.0
    assert admin._latency_score_from_average(600) == 50.0

    ts = datetime(2026, 3, 11, 15, tzinfo=UTC)  # a Wednesday
    assert admin._bucket_period_start(ts, "day") == date(2026, 3, 11)
    assert admin._bucket_period_start(ts, "week") == date(2026, 3, 9)
    assert admin._bucket_period_start(ts, "month") == date(2026, 3, 1)
    assert admin._bucket_period_end(date(2026, 3, 9), "day") == date(2026, 3, 9)
    assert admin._bucket_period_end(date(2026, 3, 9), "week") == date(2026, 3, 15)
    assert admin._bucket_period_end(date(2026, 3, 1), "month") == date(2026, 3, 31)
    assert admin._bucket_period_end(date(2026, 12, 1), "month") == date(2026, 12, 31)


def test_date_range_validation() -> None:
    assert admin._normalize_date_range(from_date=date(2026, 1, 1), to_date=date(2026, 1, 3)) == (
        date(2026, 1, 1),
        date(2026, 1, 3),
    )
    start, end = admin._normalize_date_range(from_date=None, to_date=date(2026, 2, 28))
    assert (end - start).days + 1 == admin.DEFAULT_RANGE_DAYS
    with pytest.raises(HTTPException) as inverted:
        admin._normalize_date_range(from_date=date(2026, 2, 2), to_date=date(2026, 2, 1))
    assert inverted.value.status_code == 400
    with pytest.raises(HTTPException) as too_wide:
        admin._normalize_date_range(from_date=date(2024, 1, 1), to_date=date(2026, 1, 1))
    assert "maximum" in too_wide.value.detail


def test_organization_id_from_principal_rejects_bad_context() -> None:
    def principal(org: str | None) -> SimpleNamespace:
        return SimpleNamespace(organization_id=org)

    org = uuid4()
    assert admin._organization_id_from_principal(principal(str(org))) == org  # type: ignore[arg-type]
    for bad, detail in (
        (None, "No active organization"),
        ("zzz", "organization context is invalid"),
    ):
        with pytest.raises(HTTPException) as exc:
            admin._organization_id_from_principal(principal(bad))  # type: ignore[arg-type]
        assert exc.value.status_code == 403 and detail in exc.value.detail


def test_dashboard_bucket_accumulator_routes_events_by_feature_area() -> None:
    assert admin._event_feature_area("") == "other"
    assert admin._event_feature_area("chat.answer") == "chat"
    assert admin._event_feature_area("automation.utility") == "automation"
    assert admin._event_feature_area("billing.x") == "other"

    user = uuid4()
    bucket = admin._DashboardBucketAccumulator(date(2026, 1, 1), date(2026, 1, 1))
    for event in (
        _event(
            "chat.answer",
            user_id=user,
            input_tokens=10,
            output_tokens=5,
            cost_usd=Decimal("0.5"),
            metadata={"confidence": 0.8, "latency_ms": 100},
        ),
        _event("agent.runtime", user_id=user),
        _event("agent.tool_call"),
        _event("evaluation.run"),
        _event("pipeline.index", metadata={"status": "failed"}),
        _event("pipeline.index"),
        _event("api.call", metadata={"latency_ms": -50}),
        _event("automation.chat_completion"),
    ):
        bucket.add_event(event)
    assert bucket.questions_asked == 2  # chat + agent.tool_call fall through to "other"
    assert bucket.agent_runs == 1
    assert bucket.evaluation_runs == 1
    assert bucket.failed_indexing_jobs == 1 and bucket.indexing_jobs == 1
    assert bucket.api_calls == 1
    assert bucket.active_users() == 1
    assert bucket.input_tokens == 10 and bucket.estimated_cost_usd == Decimal("0.5")
    assert bucket.average_confidence() == 0.8
    assert bucket.average_latency_ms() == 50.0  # (100 + max(0, -50)) / 2
    empty = admin._DashboardBucketAccumulator(date(2026, 1, 1), date(2026, 1, 1))
    assert empty.average_confidence() is None and empty.average_latency_ms() is None


def test_agent_diagnostics_accumulator_counts_statuses() -> None:
    acc = admin._AgentDiagnosticsAccumulator(date(2026, 1, 1), date(2026, 1, 1))
    events = [
        _event(
            "agent.runtime",
            metadata={
                "status": "completed",
                "confidence": 0.5,
                "steps_executed": 3,
                "tool_calls_executed": 2,
            },
            input_tokens=4,
            output_tokens=6,
            cost_usd=Decimal("0.25"),
        ),
        _event("agent.runtime", metadata={"status": "failed"}),
        _event("agent.runtime", metadata={"status": "waiting_approval"}),
        _event("agent.runtime", metadata={"status": "cancelled"}),
        _event("agent.runtime", metadata={"status": "running"}),
        _event("agent.tool_call", metadata={"success": True}),
        _event("agent.tool_call", metadata={"success": "yes"}),
        _event("agent.approval", metadata={"status": "approved"}),
        _event("agent.approval", metadata={"status": "rejected"}),
        _event("agent.approval", metadata={"status": "pending"}),
        _event("chat.answer"),
    ]
    for event in events:
        acc.add_event(event)
    assert (acc.runs_completed, acc.runs_failed, acc.runs_waiting_approval) == (1, 1, 1)
    assert (acc.runs_cancelled, acc.runs_started) == (1, 1)
    assert acc.steps_executed == 3 and acc.tool_calls_executed == 2
    assert acc.total_tokens == 10 and acc.total_cost_usd == Decimal("0.25")
    assert (acc.tool_calls_succeeded, acc.tool_calls_failed) == (1, 1)
    assert (acc.approvals_approved, acc.approvals_rejected, acc.approvals_requested) == (1, 1, 1)
    assert acc.average_confidence() == 0.5
    assert (
        admin._AgentDiagnosticsAccumulator(date(2026, 1, 1), date(2026, 1, 1)).average_confidence()
        is None
    )


@pytest.mark.asyncio
async def test_audit_log_routes_refuse_cross_organization_filter(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    foreign = uuid4()
    for path in ("/api/v1/admin/audit-logs", "/api/v1/admin/audit-logs/export"):
        r = await cov_client.get(path, headers=headers, params={"organization_id": str(foreign)})
        assert r.status_code == 403
        assert r.json()["detail"] == "Cross-organization audit access is not allowed"

    r = await cov_client.get(
        "/api/v1/admin/audit-logs", headers=headers, params={"organization_id": str(org.id)}
    )
    assert r.status_code == 200
    r = await cov_client.get(
        "/api/v1/admin/audit-logs",
        headers=headers,
        params={"entity": "document", "resource_type": "collection"},
    )
    assert r.status_code == 400
    assert "must match" in r.json()["detail"]
    assert isinstance(UUID(str(org.id)), UUID)
