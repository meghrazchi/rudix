# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from datetime import date
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.auth.services.account_recovery_service import AccountChange
from app.interfaces.http import auth_account, provider_observability
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

ACCESS = "/api/v1/admin/permissions-access"


@pytest.mark.asyncio
async def test_permissions_access_charts_and_rows_are_org_scoped(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, org_b, _ = await seed_principal(db_session, OrganizationRole.admin)

    charts = await cov_client.get(f"{ACCESS}/charts", headers=headers)
    assert charts.status_code == 200
    rows = await cov_client.get(f"{ACCESS}/rows", headers=headers, params={"page_size": 5})
    assert rows.status_code == 200
    body = rows.json()
    assert body["page"] == 1
    assert body["page_size"] == 5
    assert (body["items"], body["total"]) == ([], 0)

    _, member_headers = await seed_user(db_session, org_b, OrganizationRole.member)
    for path in ("charts", "rows"):
        assert (await cov_client.get(f"{ACCESS}/{path}", headers=member_headers)).status_code == 403


def test_provider_observability_date_range_validation() -> None:
    resolve = provider_observability._resolve_date_range
    with pytest.raises(HTTPException) as reversed_range:
        resolve(date(2025, 3, 2), date(2025, 3, 1))
    assert reversed_range.value.status_code == 400
    assert reversed_range.value.detail == "from must be less than or equal to to"
    assert resolve(date(2025, 3, 1), date(2025, 3, 2)) == (date(2025, 3, 1), date(2025, 3, 2))


def test_slo_suggestions_flag_each_breached_threshold() -> None:
    build = provider_observability._build_slo_suggestions
    assert build(None, None, None, None, None) == []
    assert build(0.0, 0.0, 0.0, 100.0, 200.0) == []
    suggestions = build(0.5, 0.5, 0.5, 9_000.0, 20_000.0)
    assert [s.metric for s in suggestions] == [
        "failure_rate",
        "timeout_rate",
        "fallback_rate",
        "avg_latency_ms",
        "p95_latency_ms",
    ]
    latency = suggestions[3]
    assert latency.current_value == 9000.0
    assert latency.suggested_threshold == provider_observability._SLO_LATENCY_WARN_MS
    assert suggestions[4].suggested_threshold == provider_observability._SLO_P95_LATENCY_WARN_MS


def test_account_tasks_are_sent_by_name_and_mail_needs_an_organization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.workers import celery_app as celery_module
    import app.workers.email_tasks as email_tasks

    sent: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        celery_module.celery_app,
        "send_task",
        lambda name, kwargs=None: sent.append((name, kwargs or {})),
    )
    auth_account.enqueue_account_task("tasks.demo", {"email": "a@example.com"})
    assert sent == [("tasks.demo", {"email": "a@example.com"})]

    dispatched: list[dict[str, Any]] = []
    monkeypatch.setattr(email_tasks, "dispatch_email", lambda **kw: dispatched.append(kw))
    auth_account._send_password_changed_email(
        AccountChange(
            user_id=uuid4(), organization_id=None, email="a@example.com", display_name=None
        )
    )
    assert dispatched == []
    org_id = uuid4()
    auth_account._send_password_changed_email(
        AccountChange(
            user_id=uuid4(), organization_id=org_id, email="a@example.com", display_name="A"
        )
    )
    assert len(dispatched) == 1
    assert dispatched[0]["organization_id"] == str(org_id)
    assert dispatched[0]["recipient_email"] == "a@example.com"
