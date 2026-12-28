from __future__ import annotations

import os
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from app.domains.model_provider.services import model_provider_service
from app.domains.quota.schemas.quota_schemas import QuotaType, ResetWindow
from app.domains.quota.services import quota_service
from app.domains.quota.services.plan_enforcement_service import PlanEnforcementService
from app.domains.realtime import events as realtime_events
from app.domains.reports.services.report_service import ReportService

NOW = datetime(2030, 5, 17, 13, 45, 30, 123456, tzinfo=UTC)


def test_next_reset_for_every_window() -> None:
    reset = quota_service._compute_next_reset
    assert reset(ResetWindow.none, NOW) is None
    assert reset(ResetWindow.per_minute, NOW) == datetime(2030, 5, 17, 13, 46, tzinfo=UTC)
    assert reset(ResetWindow.per_hour, NOW) == datetime(2030, 5, 17, 14, 0, tzinfo=UTC)
    assert reset(ResetWindow.per_day, NOW) == datetime(2030, 5, 18, tzinfo=UTC)
    assert reset(ResetWindow.per_month, NOW) == datetime(2030, 6, 1, tzinfo=UTC)
    december = datetime(2030, 12, 31, 23, 59, tzinfo=UTC)
    assert reset(ResetWindow.per_month, december) == datetime(2031, 1, 1, tzinfo=UTC)
    assert reset("fortnightly", NOW) is None


@pytest.mark.asyncio
async def test_deleting_a_missing_quota_policy_is_a_no_op(db_session: AsyncSession) -> None:
    assert (
        await quota_service.delete_policy_with_log(
            db_session, organization_id=uuid4(), deleted_by_id=None, change_note=None
        )
        is None
    )


@pytest.mark.asyncio
async def test_dashboard_flags_overages_from_the_seat_count(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def many_seats(*_a: Any, **_k: Any) -> int:
        return 9

    real = quota_service.get_effective_limits

    def tight(policy: Any) -> dict[Any, dict[str, Any]]:
        limits = dict(real(policy))
        limits[QuotaType.seats] = {
            "soft_limit": 2,
            "hard_limit": 3,
            "reset_window": ResetWindow.none,
        }
        return limits

    monkeypatch.setattr(quota_service, "_current_seat_count", many_seats)
    monkeypatch.setattr(quota_service, "get_effective_limits", tight)
    dashboard = await quota_service.get_quota_dashboard(db_session, organization_id=uuid4())
    seats = next(item for item in dashboard.quota_usage if item.quota_type == QuotaType.seats)
    assert (seats.current_value, seats.over_soft_limit, seats.over_hard_limit) == (9, True, True)
    assert dashboard.has_overages is True


def test_plan_limit_messages() -> None:
    build = PlanEnforcementService._build_message
    base = {"current_value": 4, "requested_amount": 2}
    assert (
        build(quota_type=QuotaType.seats, resource="team seats", hard_limit=5, **base)
        == "Your plan seat limit has been reached."
    )
    assert (
        build(quota_type=QuotaType.seats, resource="team seats", hard_limit=None, **base)
        == "Your current seat allocation is not available."
    )
    uncapped = build(
        quota_type=QuotaType.agent_runs, resource="agent runs", hard_limit=None, **base
    )
    assert uncapped == "Agent Runs usage is over the configured plan limit."
    capped = build(quota_type=QuotaType.agent_runs, resource="agent runs", hard_limit=5, **base)
    assert capped == "Agent Runs usage would exceed the plan limit (6/5)."


def test_llm_key_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = model_provider_service.app_settings
    monkeypatch.setattr(settings, "openai_api_key", None)
    assert model_provider_service._llm_key_configured() is False
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("   "))
    assert model_provider_service._llm_key_configured() is False
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("sk-live"))
    assert model_provider_service._llm_key_configured() is True


@pytest.mark.asyncio
async def test_resetting_missing_model_provider_settings_is_a_no_op(
    db_session: AsyncSession,
) -> None:
    assert (
        await model_provider_service.delete_settings_with_log(
            db_session, organization_id=uuid4(), deleted_by_id=None, change_note=None
        )
        is None
    )


def test_report_statement_applies_every_optional_filter() -> None:
    ids = {name: uuid4() for name in ("workspace", "collection", "connector", "user", "team")}
    source = uuid4()
    stmt = ReportService._filtered(
        organization_id=uuid4(),
        from_at=NOW,
        to_at=NOW,
        category="answer",
        workspace_id=ids["workspace"],
        collection_id=ids["collection"],
        connector_id=ids["connector"],
        user_id=ids["user"],
        team_id=ids["team"],
        source_id=source,
    )
    sql = str(stmt)
    for column in (
        "category",
        "workspace_id",
        "collection_id",
        "connector_id",
        "user_id",
        "team_id",
        "source_id",
    ):
        assert f"report_events.{column} =" in sql
    unfiltered = str(
        ReportService._filtered(
            organization_id=uuid4(),
            from_at=NOW,
            to_at=NOW,
            category=None,
            workspace_id=None,
            collection_id=None,
            connector_id=None,
            user_id=None,
            team_id=None,
            source_id=None,
        )
    )
    assert "report_events.category =" not in unfiltered


def test_realtime_payload_values_accept_enum_members_only_when_short_strings() -> None:
    class Status(StrEnum):
        running = "running"

    class Numeric:
        value = 5

    assert realtime_events._scalar(Status.running) == "running"
    assert realtime_events._scalar(Numeric()) is None
    assert realtime_events._scalar("x" * 200) is None
    assert realtime_events._scalar(7) is None
