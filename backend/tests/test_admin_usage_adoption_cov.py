# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.interfaces.http import admin_usage_adoption as adoption
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/usage-adoption"


class _RecordingEmail:
    def __init__(self, result: bool = True) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def send_email(self, session: object, **kwargs: Any) -> bool:
        self.calls.append(kwargs)
        return self.result


def test_org_id_and_date_parsing_guards() -> None:
    good = uuid4()

    def principal(org: str | None) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(user_id=str(good), organization_id=org, auth_provider="t")

    assert adoption._org_id(principal(str(good))) == good
    for org, detail in ((None, "No active organization"), ("x", "Invalid organization")):
        with pytest.raises(HTTPException) as exc:
            adoption._org_id(principal(org))
        assert exc.value.status_code == 403 and detail in exc.value.detail
    assert adoption._parse_date(None) is None
    assert adoption._parse_date("2026-03-04").isoformat() == "2026-03-04"  # type: ignore[union-attr]
    with pytest.raises(HTTPException) as exc:
        adoption._parse_date("04/03/2026")
    assert exc.value.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", ["summary", "charts", "funnel", "users", "export"])
async def test_endpoints_reject_malformed_dates_and_non_admins(
    cov_client: AsyncClient, db_session: AsyncSession, suffix: str
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)

    r = await cov_client.get(f"{BASE}/{suffix}", headers=headers, params={"from": "yesterday"})
    assert r.status_code == 422
    assert r.json()["detail"] == "Dates must be in YYYY-MM-DD format"
    assert (await cov_client.get(f"{BASE}/{suffix}", headers=member_headers)).status_code == 403
    assert (await cov_client.get(f"{BASE}/{suffix}")).status_code == 401


@pytest.mark.asyncio
async def test_export_and_summary_with_valid_filters(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, _, headers = await seed_principal(db_session, OrganizationRole.owner)
    params = {"from": "2026-01-01", "to": "2026-01-31"}

    r = await cov_client.get(f"{BASE}/export", headers=headers, params=params)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"] == "attachment; filename=usage-adoption.csv"
    assert user.email in r.text or r.text.strip() != ""

    r = await cov_client.get(f"{BASE}/summary", headers=headers, params=params)
    assert r.status_code == 200
    r = await cov_client.get(f"{BASE}/users", headers=headers, params={"page": 1, "page_size": 5})
    assert r.status_code == 200
    r = await cov_client.get(f"{BASE}/users", headers=headers, params={"page": 0})
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_onboarding_reminder_sends_only_for_members_of_the_org(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder = _RecordingEmail()
    monkeypatch.setattr(adoption, "_email_service", recorder)
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    colleague, _ = await seed_user(db_session, org, OrganizationRole.member)
    outsider, _, _ = await seed_principal(db_session, OrganizationRole.member)

    r = await cov_client.post(f"{BASE}/users/{colleague.id}/onboarding-reminder", headers=headers)
    assert r.status_code == 200
    assert r.json() == {"sent": True}
    call = recorder.calls[0]
    assert call["recipient_email"] == colleague.email
    assert call["organization_id"] == org.id
    assert call["template_name"] == "onboarding_reminder.html"
    assert call["subject"] == "Finish setting up Cov Org"
    assert call["template_context"]["org_name"] == "Cov Org"

    recorder.result = False
    r = await cov_client.post(f"{BASE}/users/{colleague.id}/onboarding-reminder", headers=headers)
    assert r.json() == {"sent": False}

    before = len(recorder.calls)
    r = await cov_client.post(f"{BASE}/users/{outsider.id}/onboarding-reminder", headers=headers)
    assert r.status_code == 404 and r.json()["detail"] == "User not found"
    r = await cov_client.post(f"{BASE}/users/{uuid4()}/onboarding-reminder", headers=headers)
    assert r.status_code == 404
    r = await cov_client.post(f"{BASE}/users/nope/onboarding-reminder", headers=headers)
    assert r.status_code == 422 and r.json()["detail"] == "Invalid user_id format"
    assert len(recorder.calls) == before
