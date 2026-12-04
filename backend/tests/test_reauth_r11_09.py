"""Password re-authentication and ``require_recent_auth`` (1.1.0, R11-09)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from mfa_support import (
    API,
    PASSWORD,
    bearer,
    login,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
    seed_member,
    seed_org,
    signed_in_enrolled,
    step_up_token,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.auth.models import AuthenticatedPrincipal
from app.auth.recent_auth import (
    REAUTH_HEADER,
    RECENT_AUTH_MAX_AGE_SECONDS,
    require_recent_auth,
    step_up_applies,
)
from app.auth.step_up import STEP_UP_HEADER, _too_old
from app.auth.token_codec import create_app_access_token
from app.core.config import settings
from app.core.step_up_context import current_step_up_action
from app.domains.auth.schemas.reauth import ReauthRequest
from app.domains.auth.services import one_time_tokens
from app.interfaces.http import auth_reauth
from app.models.auth_one_time_token import AuthOneTimeToken
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog
from app.models.user import User

# asyncio_mode = "auto": no module-level asyncio mark (it warns on the sync tests).

URL = f"{API}/auth/reauthenticate"
ACTION = "model_credential.set"


async def _signed_in(client: AsyncClient, db_session: AsyncSession) -> tuple[User, str]:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    response = await login(client, user)
    assert response.status_code == 200, response.text
    return user, str(response.json()["access_token"])


async def _audit_actions(db_session: AsyncSession, user_id: UUID) -> list[str]:
    rows = await db_session.execute(select(AuditLog.action).where(AuditLog.user_id == user_id))
    return list(rows.scalars())


def _principal(user: User, session_id: str | None, provider: str = "app") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(user.id),
        organization_id=str(user.organization_id),
        roles=["owner"],
        auth_provider=provider,
        auth_session_id=session_id,
    )


def _request(headers: dict[str, str] | None = None) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "method": "PUT", "path": "/", "headers": raw})


async def _run(dependency: Any, request: Request, principal: Any, db: AsyncSession) -> str | None:
    """Enter the dependency; return the step-up action marked while the route runs."""
    generator = dependency(request, principal, db)
    await generator.__anext__()
    marked = current_step_up_action()
    with pytest.raises(StopAsyncIteration):
        await generator.__anext__()
    return marked


def _session_id(access_token: str) -> str:
    from app.auth.token_codec import decode_app_access_token

    return str(decode_app_access_token(access_token)["session_id"])


# --- POST /auth/reauthenticate -----------------------------------------------------------


async def test_reauthenticate_issues_a_single_use_session_bound_token(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user, access = await _signed_in(mfa_client, db_session)
    response = await mfa_client.post(URL, headers=bearer(access), json={"password": PASSWORD})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["expires_in"] == settings.auth_reauth_ttl_seconds
    assert PASSWORD not in response.text
    row = (
        await db_session.execute(
            select(AuthOneTimeToken).where(AuthOneTimeToken.user_id == user.id)
        )
    ).scalar_one()
    assert row.purpose == "reauth" and str(row.session_id) == _session_id(access)
    assert body["reauth_token"] not in row.token_hash
    assert "auth.reauth.succeeded" in await _audit_actions(db_session, user.id)


async def test_wrong_password_counts_towards_the_lockout(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user, access = await _signed_in(mfa_client, db_session)
    for _ in range(5):
        refused = await mfa_client.post(URL, headers=bearer(access), json={"password": "nope"})
        assert refused.status_code == 401
        assert refused.json()["detail"]["code"] == "invalid_password"
    locked = await mfa_client.post(URL, headers=bearer(access), json={"password": PASSWORD})
    assert locked.status_code == 423
    assert locked.json()["detail"]["code"] == "account_locked"
    actions = await _audit_actions(db_session, user.id)
    assert actions.count("auth.reauth.failed") == 5
    audit_rows = (
        await db_session.execute(select(AuditLog).where(AuditLog.user_id == user.id))
    ).scalars()
    assert all("nope" not in str(row.metadata_json) for row in audit_rows)


async def test_account_without_password_or_session_cannot_reauthenticate(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    sso_user = await seed_member(
        db_session, organization=org, role=OrganizationRole.owner, password=None
    )
    sessionless = create_app_access_token(
        user_id=str(sso_user.id), organization_id=str(org.id), role="owner"
    )
    no_session = await mfa_client.post(URL, headers=bearer(sessionless), json={"password": "x"})
    assert no_session.status_code == 409
    assert no_session.json()["detail"]["code"] == "reauth_unavailable"

    from mfa_support import seed_session_row

    access, _ = await seed_session_row(db_session, sso_user, org.id, auth_method="sso")
    no_password = await mfa_client.post(URL, headers=bearer(access), json={"password": "x"})
    assert no_password.status_code == 409
    assert no_password.json()["detail"]["code"] == "reauth_unavailable"


async def test_validation_error_does_not_echo_the_password(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    _, access = await _signed_in(mfa_client, db_session)
    secret = "x" * 1025
    response = await mfa_client.post(URL, headers=bearer(access), json={"password": secret})
    assert response.status_code == 422
    assert secret not in response.text


async def test_unknown_user_is_refused(db_session: AsyncSession) -> None:
    ghost = User(id=uuid4(), email="ghost@example.com", external_auth_id="ghost")
    with pytest.raises(HTTPException) as caught:
        await auth_reauth.reauthenticate(
            ReauthRequest(password="x"),  # type: ignore[arg-type]
            _request(),
            _principal(ghost, str(uuid4())),
            db_session,
        )
    assert caught.value.status_code == 401


# --- require_recent_auth -----------------------------------------------------------------


async def test_password_path_requires_and_consumes_a_reauth_token(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user, access = await _signed_in(mfa_client, db_session)
    principal = _principal(user, _session_id(access))
    dependency = require_recent_auth(ACTION)

    with pytest.raises(HTTPException) as missing:
        await _run(dependency, _request(), principal, db_session)
    assert missing.value.status_code == 403
    assert missing.value.detail["code"] == "reauth_required"

    issued = await mfa_client.post(URL, headers=bearer(access), json={"password": PASSWORD})
    token = issued.json()["reauth_token"]
    assert await _run(dependency, _request({REAUTH_HEADER: token}), principal, db_session) == (
        ACTION
    )
    assert current_step_up_action() is None

    with pytest.raises(HTTPException) as replay:
        await _run(dependency, _request({REAUTH_HEADER: token}), principal, db_session)
    assert replay.value.detail["code"] == "reauth_required"
    actions = await _audit_actions(db_session, user.id)
    assert actions.count("auth.reauth.failed") == 2


async def test_reauth_token_is_bound_to_its_session(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user, access = await _signed_in(mfa_client, db_session)
    issued = await mfa_client.post(URL, headers=bearer(access), json={"password": PASSWORD})
    token = issued.json()["reauth_token"]
    for session_id in (str(uuid4()), None):
        with pytest.raises(HTTPException) as caught:
            await _run(
                require_recent_auth(ACTION),
                _request({REAUTH_HEADER: token}),
                _principal(user, session_id),
                db_session,
            )
        assert caught.value.detail["code"] == "reauth_required"


async def test_enrolled_users_step_up_with_their_second_factor(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    principal = _principal(user, _session_id(enrolled.access_token))
    dependency = require_recent_auth(ACTION)
    assert await step_up_applies(db_session, user.id)

    with pytest.raises(HTTPException) as refused:
        await _run(dependency, _request(), principal, db_session)
    assert refused.value.detail["code"] == "step_up_required"

    token = await step_up_token(mfa_client, db_session, enrolled)
    marked = await _run(dependency, _request({STEP_UP_HEADER: token}), principal, db_session)
    assert marked == ACTION


async def test_recent_auth_refuses_a_step_up_older_than_ten_minutes(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    monkeypatch.setattr(settings, "auth_step_up_ttl_seconds", 900)
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    principal = _principal(user, _session_id(enrolled.access_token))
    token = await step_up_token(mfa_client, db_session, enrolled)
    later = datetime.now(UTC) + timedelta(seconds=RECENT_AUTH_MAX_AGE_SECONDS + 60)
    monkeypatch.setattr(one_time_tokens, "clock", lambda: later)
    with pytest.raises(HTTPException) as stale:
        await _run(
            require_recent_auth(ACTION), _request({STEP_UP_HEADER: token}), principal, db_session
        )
    assert stale.value.detail["code"] == "step_up_required"
    # Consumed all the same: it cannot be replayed once the clock is back.
    monkeypatch.setattr(one_time_tokens, "clock", lambda: datetime.now(UTC))
    with pytest.raises(HTTPException):
        await _run(
            require_recent_auth(ACTION), _request({STEP_UP_HEADER: token}), principal, db_session
        )


def test_step_up_age_reads_naive_and_aware_issue_times(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(one_time_tokens, "clock", lambda: now)
    fresh = AuthOneTimeToken(created_at=now - timedelta(seconds=599))
    old_naive = AuthOneTimeToken(created_at=(now - timedelta(seconds=601)).replace(tzinfo=None))
    assert _too_old(fresh, None) is False
    assert _too_old(fresh, 600) is False
    assert _too_old(old_naive, 600) is True


async def test_modes_decide_the_path(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user, access = await _signed_in(mfa_client, db_session)
    principal = _principal(user, _session_id(access))

    monkeypatch.setattr(settings, "auth_step_up_mode", "required")
    assert await step_up_applies(db_session, user.id)
    with pytest.raises(HTTPException) as required:
        await _run(require_recent_auth(ACTION), _request(), principal, db_session)
    assert required.value.detail["code"] == "step_up_requires_mfa"

    monkeypatch.setattr(settings, "auth_step_up_mode", "off")
    assert not await step_up_applies(db_session, user.id)
    with pytest.raises(HTTPException) as off:
        await _run(require_recent_auth(ACTION), _request(), principal, db_session)
    assert off.value.detail["code"] == "reauth_required"


async def test_external_identity_providers_are_exempt(db_session: AsyncSession) -> None:
    ghost = User(id=uuid4(), organization_id=uuid4(), email="e@example.com")
    marked = await _run(
        require_recent_auth(ACTION), _request(), _principal(ghost, None, "clerk"), db_session
    )
    assert marked is None


async def test_external_principal_cannot_request_a_reauth_token(db_session: AsyncSession) -> None:
    ghost = User(id=uuid4(), organization_id=uuid4(), email="e@example.com")
    with pytest.raises(HTTPException) as caught:
        await auth_reauth.reauthenticate(
            ReauthRequest(password="x"),  # type: ignore[arg-type]
            _request(),
            _principal(ghost, str(uuid4()), "supabase"),
            db_session,
        )
    assert caught.value.status_code == 409


def test_malformed_ids_read_as_none() -> None:
    from app.auth import recent_auth

    principal = AuthenticatedPrincipal(
        user_id=str(uuid4()), organization_id="not-a-uuid", auth_provider="app"
    )
    assert recent_auth._uuid("not-a-uuid") is None
    assert auth_reauth._org_uuid(principal) is None
