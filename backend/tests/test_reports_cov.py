# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.interfaces.http import reports
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/reports"
ENDPOINTS = (BASE, f"{BASE}/answer-quality")


def test_ids_rejects_missing_or_malformed_context() -> None:
    org, user = uuid4(), uuid4()

    def principal(org_id: str | None, user_id: str) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(user_id=user_id, organization_id=org_id, auth_provider="t")

    assert reports._ids(principal(str(org), str(user))) == (org, user)
    for bad in (principal(None, str(user)), principal("x", str(user)), principal(str(org), "y")):
        with pytest.raises(HTTPException) as exc:
            reports._ids(bad)
        assert exc.value.status_code == 403
        assert exc.value.detail == "Invalid organization context"


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ENDPOINTS)
async def test_report_date_window_validation(
    cov_client: AsyncClient, db_session: AsyncSession, path: str
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)

    r = await cov_client.get(
        path, headers=headers, params={"from": "2026-01-01T00:00:00", "to": "2026-01-02T00:00:00Z"}
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "Report timestamps must include a timezone"

    r = await cov_client.get(
        path,
        headers=headers,
        params={"from": "2026-02-02T00:00:00Z", "to": "2026-02-01T00:00:00Z"},
    )
    assert r.status_code == 422 and r.json()["detail"] == "from must be before or equal to to"

    r = await cov_client.get(
        path,
        headers=headers,
        params={"from": "2024-01-01T00:00:00Z", "to": "2026-01-01T00:00:00Z"},
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "Report date range cannot exceed 366 days"

    r = await cov_client.get(
        path,
        headers=headers,
        params={"from": "2026-01-01T00:00:00Z", "to": "2026-01-31T00:00:00Z"},
    )
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_report_access_roles_and_missing_answer(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, admin_headers = await seed_principal(db_session, OrganizationRole.admin)
    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    _, reviewer_headers = await seed_user(db_session, org, OrganizationRole.reviewer)

    for path in ENDPOINTS:
        assert (await cov_client.get(path, headers=member_headers)).status_code == 403
        assert (await cov_client.get(path)).status_code == 401
    # reviewers may read answer-quality but not the general report
    assert (await cov_client.get(BASE, headers=reviewer_headers)).status_code == 403
    r = await cov_client.get(f"{BASE}/answer-quality", headers=reviewer_headers)
    assert r.status_code == 200

    r = await cov_client.get(f"{BASE}/answer-quality/{uuid4()}", headers=admin_headers)
    assert r.status_code == 404
    assert r.json()["detail"] == "Answer not found or inaccessible"
    r = await cov_client.get(f"{BASE}/answer-quality/not-a-uuid", headers=admin_headers)
    assert r.status_code == 422
    r = await cov_client.get(
        f"{BASE}/answer-quality", headers=admin_headers, params={"confidence": "bogus"}
    )
    assert r.status_code == 422
    r = await cov_client.get(
        f"{BASE}/answer-quality", headers=admin_headers, params={"sort": "nonsense"}
    )
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_report_event_ingestion_is_idempotent_and_org_scoped(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    event = {
        "category": "question",
        "event_type": "chat.asked",
        "occurred_at": "2026-03-01T10:00:00Z",
        "count": 3,
        "idempotency_key": "evt-1",
    }
    first = await cov_client.post(f"{BASE}/events", headers=headers, json=event)
    assert first.status_code == 201, first.text
    assert first.json()["accepted"] is True and first.json()["deduplicated"] is False

    again = await cov_client.post(f"{BASE}/events", headers=headers, json=event)
    assert again.status_code == 201
    assert again.json()["deduplicated"] is True
    assert again.json()["id"] == first.json()["id"]

    r = await cov_client.post(f"{BASE}/events", headers=headers, json={**event, "extra": 1})
    assert r.status_code == 422
    r = await cov_client.post(
        f"{BASE}/events", headers=headers, json={**event, "event_type": "Bad Type!"}
    )
    assert r.status_code == 422

    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    r = await cov_client.post(f"{BASE}/events", headers=member_headers, json=event)
    assert r.status_code == 403
