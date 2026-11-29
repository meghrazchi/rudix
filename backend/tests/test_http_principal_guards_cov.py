"""Unit coverage for the principal / request parsing guards used by HTTP routers.

Every organization-scoped route resolves the organization from the authenticated
principal first. These tests pin the safe-failure behaviour: a principal without a
usable organization or user id is rejected with 403, never silently accepted.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.auth.models import AuthenticatedPrincipal
from app.interfaces.http import (
    admin_governance,
    admin_onboarding,
    admin_permissions_access,
    admin_trust_analytics,
    connector_platform,
    model_provider_settings,
    notifications,
    pipeline,
)


def _principal(*, org: str | None, user: str | None = None) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=user or str(uuid4()), organization_id=org, auth_provider="app"
    )


def _request(*, state_id: object = None, header: str | None = None) -> SimpleNamespace:
    headers = {"x-request-id": header} if header else {}
    return SimpleNamespace(
        state=SimpleNamespace(request_id=state_id) if state_id is not None else SimpleNamespace(),
        headers=headers,
    )


ORG_GUARDS = [
    admin_governance._organization_id_from_principal,
    admin_trust_analytics._organization_id,
    model_provider_settings._org_id,
    pipeline._organization_id_from_principal,
    connector_platform._org_id,
    admin_permissions_access._org_id,
    admin_onboarding._org_id,
]


@pytest.mark.parametrize("guard", ORG_GUARDS, ids=lambda g: f"{g.__module__}.{g.__name__}")
def test_org_guard_rejects_missing_organization(guard) -> None:
    with pytest.raises(HTTPException) as err:
        guard(_principal(org=None))
    assert err.value.status_code == 403
    assert "organization" in str(err.value.detail).lower()


@pytest.mark.parametrize("guard", ORG_GUARDS, ids=lambda g: f"{g.__module__}.{g.__name__}")
def test_org_guard_accepts_valid_organization(guard) -> None:
    org = uuid4()
    assert guard(_principal(org=str(org))) == org


@pytest.mark.parametrize(
    "guard",
    [g for g in ORG_GUARDS if g is not admin_onboarding._org_id],
    ids=lambda g: f"{g.__module__}.{g.__name__}",
)
def test_org_guard_rejects_malformed_organization(guard) -> None:
    with pytest.raises(HTTPException) as err:
        guard(_principal(org="not-a-uuid"))
    assert err.value.status_code == 403
    assert "invalid" in str(err.value.detail).lower()


@pytest.mark.parametrize(
    "guard",
    [admin_governance._user_id_from_principal, model_provider_settings._user_id],
    ids=lambda g: f"{g.__module__}.{g.__name__}",
)
def test_user_guard_rejects_malformed_user_id(guard) -> None:
    user = uuid4()
    assert guard(_principal(org=str(uuid4()), user=str(user))) == user
    with pytest.raises(HTTPException) as err:
        guard(_principal(org=str(uuid4()), user="svc_not-a-uuid"))
    assert err.value.status_code == 403


def test_notifications_principal_guard() -> None:
    user, org = uuid4(), uuid4()
    assert notifications._principal_user_and_org(_principal(org=str(org), user=str(user))) == (
        user,
        org,
    )
    for bad in (_principal(org=None), _principal(org="x"), _principal(org=str(org), user="x")):
        with pytest.raises(HTTPException) as err:
            notifications._principal_user_and_org(bad)
        assert err.value.status_code == 403


@pytest.mark.parametrize(
    "fn",
    [admin_governance._request_id_from_request, model_provider_settings._request_id],
    ids=lambda f: f"{f.__module__}.{f.__name__}",
)
def test_request_id_prefers_state_then_header(fn) -> None:
    assert fn(_request(state_id="req-state", header="req-header")) == "req-state"
    assert fn(_request(state_id="   ", header="req-header")) == "req-header"
    assert fn(_request(header="req-header")) == "req-header"
    assert fn(_request()) is None


def test_trust_analytics_date_range_validation() -> None:
    today = datetime.now(UTC).date()
    start, end = admin_trust_analytics._resolve_date_range(None, None)
    assert end == today
    assert (end - start).days + 1 == admin_trust_analytics._DEFAULT_RANGE_DAYS

    with pytest.raises(HTTPException) as err:
        admin_trust_analytics._resolve_date_range(today, today - timedelta(days=1))
    assert err.value.status_code == 400
    assert err.value.detail == "from must be less than or equal to to"

    too_long = today - timedelta(days=admin_trust_analytics._MAX_RANGE_DAYS)
    with pytest.raises(HTTPException) as err:
        admin_trust_analytics._resolve_date_range(too_long, today)
    assert err.value.status_code == 400
    assert "maximum" in str(err.value.detail)

    lo, hi = admin_trust_analytics._to_datetime_bounds(date(2026, 1, 1), date(2026, 1, 2))
    assert lo == datetime(2026, 1, 1, tzinfo=UTC)
    assert hi.date() == date(2026, 1, 2) and hi.hour == 23 and hi.tzinfo is not None


def test_pipeline_run_id_and_type_filters() -> None:
    run = uuid4()
    assert pipeline._parse_pipeline_run_id(str(run)) == run
    with pytest.raises(HTTPException) as err:
        pipeline._parse_pipeline_run_id("nope")
    assert err.value.status_code == 404
    assert err.value.detail == "Pipeline run not found"

    assert pipeline._resolve_pipeline_type_filters(None) is None
    assert pipeline._resolve_pipeline_type_filters("chat.answer")
    with pytest.raises(HTTPException) as err:
        pipeline._resolve_pipeline_type_filters("bogus.type")
    assert err.value.status_code == 422
    assert err.value.detail["code"] == "invalid_pipeline_type"


def test_permissions_access_date_parsing() -> None:
    assert admin_permissions_access._parse_date(None) is None
    assert admin_permissions_access._parse_date("2026-03-04") == date(2026, 3, 4)
    with pytest.raises(HTTPException) as err:
        admin_permissions_access._parse_date("03/04/2026")
    assert err.value.status_code == 422
    assert err.value.detail == "Dates must be in YYYY-MM-DD format"
