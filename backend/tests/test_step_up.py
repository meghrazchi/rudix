"""Step-up for sensitive actions (0.9.0, R09-02): every named route, token rules, modes."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient, Response
from mfa_support import (
    API,
    bearer,
    fresh_code,
    login,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
    seed_api_key,
    seed_member,
    seed_org,
    signed_in_enrolled,
    step_up_token,
    wrong_code,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.step_up import STEP_UP_HEADER
from app.core.config import settings
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog

pytestmark = [pytest.mark.asyncio]

_MISSING = str(uuid4())
# (method, path, json body): every route the step-up dependency guards.
STEP_UP_ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("POST", "/admin/api-keys", {"name": "k", "scopes": ["documents:read"]}),
    ("POST", f"/admin/api-keys/{_MISSING}/rotate", None),
    ("POST", f"/admin/service-accounts/{_MISSING}/tokens", {"name": "t"}),
    ("POST", f"/admin/service-accounts/{_MISSING}/tokens/{_MISSING}/rotate", None),
    ("PATCH", f"/team/members/{_MISSING}/role", {"role": "viewer"}),
    ("POST", "/admin/roles", {"name": "Auditors", "permissions": ["documents:read"]}),
    ("PATCH", f"/admin/roles/{_MISSING}", {"name": "Renamed"}),
    ("DELETE", f"/admin/roles/{_MISSING}", None),
    ("PATCH", "/admin/permissions/role-matrix/viewer", {"permissions": ["documents:read"]}),
    ("PUT", "/admin/sso", {"sso_type": "saml"}),
    ("DELETE", "/admin/sso", None),
    ("PATCH", "/security/login-policy", {"mfa_grace_period_days": 5}),
    ("POST", "/auth/mfa/recovery-codes/regenerate", None),
    ("DELETE", "/auth/mfa/totp", None),
    ("POST", f"/team/members/{_MISSING}/mfa/reset", {"reason": "lost phone"}),
]


async def _call(
    client: AsyncClient,
    method: str,
    path: str,
    body: dict[str, Any] | None,
    headers: dict[str, str],
) -> Response:
    return await client.request(method, f"{API}{path}", headers=headers, json=body)


def _code(response: Response) -> str | None:
    body = response.json()
    detail = body.get("detail")
    if isinstance(detail, dict):
        return detail.get("code")
    error = body.get("error") or {}
    details = error.get("details")
    if isinstance(details, dict) and isinstance(details.get("code"), str):
        return str(details["code"])
    return error.get("code") if isinstance(error, dict) else None


async def _owner(client: AsyncClient, db_session: AsyncSession) -> Any:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    return await signed_in_enrolled(client, db_session, user)


@pytest.mark.parametrize(("method", "path", "body"), STEP_UP_ROUTES)
async def test_named_route_requires_step_up_and_accepts_a_token(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    method: str,
    path: str,
    body: dict[str, Any] | None,
) -> None:
    enrolled = await _owner(mfa_client, db_session)
    headers = bearer(enrolled.access_token)
    refused = await _call(mfa_client, method, path, body, headers)
    assert refused.status_code == 403, refused.text
    assert _code(refused) == "step_up_required"
    token = await step_up_token(mfa_client, db_session, enrolled)
    accepted = await _call(mfa_client, method, path, body, {**headers, STEP_UP_HEADER: token})
    assert _code(accepted) not in {"step_up_required", "step_up_requires_mfa"}, accepted.text
    if path == "/auth/mfa/totp":
        # Disabling removed the factor, so the user no longer steps up (mfa_enrolled mode).
        assert accepted.status_code == 200, accepted.text
        return
    # Single use: the same token is refused afterwards.
    replay = await _call(mfa_client, method, path, body, {**headers, STEP_UP_HEADER: token})
    assert replay.status_code == 403
    assert _code(replay) == "step_up_required"


async def test_api_key_creation_succeeds_with_step_up_and_marks_the_audit_row(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    enrolled = await _owner(mfa_client, db_session)
    token = await step_up_token(mfa_client, db_session, enrolled)
    created = await mfa_client.post(
        f"{API}/admin/api-keys",
        headers={**bearer(enrolled.access_token), STEP_UP_HEADER: token},
        json={"name": "ci", "scopes": ["documents:read"]},
    )
    assert created.status_code == 201, created.text
    rows = (
        (
            await db_session.execute(
                select(AuditLog).where(AuditLog.organization_id == enrolled.user.organization_id)
            )
        )
        .scalars()
        .all()
    )
    actions = {row.action: row.metadata_json for row in rows}
    assert "auth.step_up.succeeded" in actions
    key_rows = [row for row in rows if row.action.startswith("api_key")]
    assert key_rows and all(row.metadata_json.get("step_up") is True for row in key_rows)
    assert "auth.step_up.failed" not in actions


async def test_step_up_token_is_bound_to_the_session(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    enrolled = await _owner(mfa_client, db_session)
    token = await step_up_token(mfa_client, db_session, enrolled)
    challenge = await login(mfa_client, enrolled.user)
    other = await mfa_client.post(
        f"{API}/auth/mfa/verify",
        json={
            "challenge_token": challenge.json()["challenge_token"],
            "code": await fresh_code(db_session, enrolled.user.id, enrolled.secret),
        },
    )
    other_access = other.json()["access_token"]
    response = await mfa_client.post(
        f"{API}/auth/mfa/recovery-codes/regenerate",
        headers={**bearer(other_access), STEP_UP_HEADER: token},
    )
    assert response.status_code == 403
    assert _code(response) == "step_up_required"


async def test_step_up_with_a_wrong_code_is_refused(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    enrolled = await _owner(mfa_client, db_session)
    response = await mfa_client.post(
        f"{API}/auth/mfa/step-up",
        headers=bearer(enrolled.access_token),
        json={"code": wrong_code(enrolled.secret)},
    )
    assert response.status_code == 400
    assert _code(response) == "invalid_mfa_code"
    recovery = await mfa_client.post(
        f"{API}/auth/mfa/step-up",
        headers=bearer(enrolled.access_token),
        json={"recovery_code": enrolled.recovery_codes[0]},
    )
    assert recovery.status_code == 200


async def test_step_up_is_refused_while_the_account_is_locked(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    enrolled = await _owner(mfa_client, db_session)
    for _ in range(5):
        wrong = await mfa_client.post(
            f"{API}/auth/mfa/step-up",
            headers=bearer(enrolled.access_token),
            json={"code": wrong_code(enrolled.secret)},
        )
        assert wrong.status_code == 400, wrong.text
    locked = await mfa_client.post(
        f"{API}/auth/mfa/step-up",
        headers=bearer(enrolled.access_token),
        json={"code": await fresh_code(db_session, enrolled.user.id, enrolled.secret)},
    )
    assert locked.status_code == 423, locked.text
    assert _code(locked) == "account_locked"


async def test_users_without_a_factor_pass_in_mfa_enrolled_mode(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    owner = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    token = (await login(mfa_client, owner)).json()["access_token"]
    created = await mfa_client.post(
        f"{API}/admin/api-keys",
        headers=bearer(token),
        json={"name": "ci", "scopes": ["documents:read"]},
    )
    assert created.status_code == 201, created.text
    no_factor = await mfa_client.post(
        f"{API}/auth/mfa/step-up", headers=bearer(token), json={"code": "123456"}
    )
    assert no_factor.status_code == 403
    assert _code(no_factor) == "step_up_requires_mfa"


async def test_required_mode_refuses_users_without_a_factor(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_step_up_mode", "required")
    org = await seed_org(db_session)
    owner = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    token = (await login(mfa_client, owner)).json()["access_token"]
    refused = await mfa_client.post(
        f"{API}/admin/api-keys",
        headers=bearer(token),
        json={"name": "ci", "scopes": ["documents:read"]},
    )
    assert refused.status_code == 403
    assert _code(refused) == "step_up_requires_mfa"
    status = await mfa_client.get(f"{API}/auth/mfa/status", headers=bearer(token))
    assert status.json()["step_up_required"] is True


async def test_off_mode_skips_step_up(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enrolled = await _owner(mfa_client, db_session)
    monkeypatch.setattr(settings, "auth_step_up_mode", "off")
    created = await mfa_client.post(
        f"{API}/admin/api-keys",
        headers=bearer(enrolled.access_token),
        json={"name": "ci", "scopes": ["documents:read"]},
    )
    assert created.status_code == 201, created.text


async def test_api_key_principal_never_steps_up(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_step_up_mode", "required")
    enrolled = await _owner(mfa_client, db_session)
    raw = await seed_api_key(
        db_session, enrolled.user.organization_id, enrolled.user, ["documents:read"]
    )
    response = await mfa_client.post(
        f"{API}/admin/api-keys",
        headers=bearer(raw),
        json={"name": "ci", "scopes": ["documents:read"]},
    )
    assert _code(response) not in {"step_up_required", "step_up_requires_mfa"}


async def test_disable_is_refused_while_the_organisation_requires_mfa(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    enrolled = await _owner(mfa_client, db_session)
    headers = bearer(enrolled.access_token)
    token = await step_up_token(mfa_client, db_session, enrolled)
    turned_on = await mfa_client.patch(
        f"{API}/security/login-policy",
        headers={**headers, STEP_UP_HEADER: token},
        json={"mfa_required": True, "mfa_grace_period_days": 3},
    )
    assert turned_on.status_code == 200, turned_on.text
    assert turned_on.json()["mfa_required"] is True
    assert turned_on.json()["mfa_grace_period_days"] == 3
    assert turned_on.json()["mfa_required_since"] is not None
    token = await step_up_token(
        mfa_client, db_session, enrolled, recovery_code=enrolled.recovery_codes[1]
    )
    refused = await mfa_client.delete(
        f"{API}/auth/mfa/totp", headers={**headers, STEP_UP_HEADER: token}
    )
    assert refused.status_code == 409
    assert _code(refused) == "mfa_required_by_policy"
    token = await step_up_token(
        mfa_client, db_session, enrolled, recovery_code=enrolled.recovery_codes[2]
    )
    off = await mfa_client.patch(
        f"{API}/security/login-policy",
        headers={**headers, STEP_UP_HEADER: token},
        json={"mfa_required": False},
    )
    assert off.json()["mfa_required"] is False
    assert off.json()["mfa_required_since"] is None
    policy = await mfa_client.get(f"{API}/security/login-policy", headers=headers)
    assert policy.json()["mfa_required"] is False
    token = await step_up_token(
        mfa_client, db_session, enrolled, recovery_code=enrolled.recovery_codes[3]
    )
    disabled = await mfa_client.delete(
        f"{API}/auth/mfa/totp", headers={**headers, STEP_UP_HEADER: token}
    )
    assert disabled.status_code == 200
    assert disabled.json()["disabled"] is True


async def test_requiring_mfa_needs_an_enrolled_admin(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    admin = await seed_member(db_session, organization=org, role=OrganizationRole.admin)
    token = (await login(mfa_client, admin)).json()["access_token"]
    refused = await mfa_client.patch(
        f"{API}/security/login-policy", headers=bearer(token), json={"mfa_required": True}
    )
    assert refused.status_code == 409
    assert _code(refused) == "enrol_before_requiring"
    grace = await mfa_client.patch(
        f"{API}/security/login-policy", headers=bearer(token), json={"mfa_grace_period_days": 14}
    )
    assert grace.status_code == 200
    assert grace.json()["mfa_grace_period_days"] == 14
