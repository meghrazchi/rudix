"""MFA enrolment, login challenge, recovery codes, refresh, and org policy (0.9.0, R09-02)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from mfa_support import (
    API,
    PASSWORD,
    add_membership,
    bearer,
    enrol,
    fresh_code,
    login,
    login_enrolled,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
    require_mfa,
    seed_api_key,
    seed_member,
    seed_org,
    seed_session_row,
    signed_in_enrolled,
    wrong_code,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.auth.services import mfa_secrets, one_time_tokens
from app.models.auth_session import AuthRefreshSession
from app.models.enums import OrganizationRole
from app.models.mfa import UserMfaFactor, UserMfaRecoveryCode
from app.models.organization_member import OrganizationMember
from app.models.user import User

pytestmark = [pytest.mark.asyncio, pytest.mark.both_dialects]


def _detail(response: Any) -> dict[str, Any]:
    body = response.json()
    detail = body.get("detail", body)
    if isinstance(detail, dict):
        return detail
    error = body.get("error") or {}
    return error.get("details") or error


def _code(response: Any) -> str | None:
    body = response.json()
    for candidate in (body.get("detail"), body.get("error"), body):
        if isinstance(candidate, dict):
            if isinstance(candidate.get("code"), str) and candidate["code"] not in {
                "http_error",
                "forbidden",
                "unauthorized",
                "bad_request",
                "conflict",
            }:
                return str(candidate["code"])
            details = candidate.get("details")
            if isinstance(details, dict) and isinstance(details.get("code"), str):
                return str(details["code"])
    return None


async def _factor(db_session: AsyncSession, user: User) -> UserMfaFactor:
    return (
        await db_session.execute(
            select(UserMfaFactor)
            .where(UserMfaFactor.user_id == user.id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def test_enrolment_requires_the_password(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user = await seed_member(db_session)
    token = (await login(mfa_client, user)).json()["access_token"]
    wrong = await mfa_client.post(
        f"{API}/auth/mfa/totp/enroll", headers=bearer(token), json={"password": "nope"}
    )
    assert wrong.status_code == 400
    assert _code(wrong) == "invalid_password"
    missing = await mfa_client.post(f"{API}/auth/mfa/totp/enroll", headers=bearer(token), json={})
    assert missing.status_code == 422
    status = await mfa_client.get(f"{API}/auth/mfa/status", headers=bearer(token))
    assert status.json()["enrolled"] is False
    assert status.json()["pending_enrolment"] is False


async def test_confirm_returns_codes_once_and_stores_only_ciphertext_and_hashes(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    assert len(enrolled.recovery_codes) == settings.auth_mfa_recovery_code_count
    assert all(len(code) == 11 and code[5] == "-" for code in enrolled.recovery_codes)
    again = await mfa_client.post(
        f"{API}/auth/mfa/totp/confirm",
        headers=bearer(enrolled.access_token),
        json={"code": await fresh_code(db_session, user.id, enrolled.secret)},
    )
    assert again.status_code == 400
    assert _code(again) == "invalid_or_expired_token"

    factor = await _factor(db_session, user)
    assert factor.status == "active"
    assert enrolled.secret not in factor.encrypted_secret
    assert factor.secret_key_id == settings.auth_mfa_encryption_key_id
    assert mfa_secrets.decrypt_secret(factor.encrypted_secret, key_id=factor.secret_key_id) == (
        enrolled.secret
    )
    stored = (
        (
            await db_session.execute(
                select(UserMfaRecoveryCode.code_hash).where(UserMfaRecoveryCode.user_id == user.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(stored) == len(enrolled.recovery_codes)
    normalized = {mfa_secrets.normalize_recovery_code(c) for c in enrolled.recovery_codes}
    for code_hash in stored:
        assert len(code_hash) == 64
        assert code_hash not in normalized
    status = await mfa_client.get(f"{API}/auth/mfa/status", headers=bearer(enrolled.access_token))
    assert status.json()["enrolled"] is True
    assert status.json()["recovery_codes_remaining"] == len(stored)
    assert status.json()["step_up_required"] is True


async def test_login_challenge_then_verify_opens_an_mfa_verified_session(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    challenge = await login(mfa_client, user)
    assert challenge.status_code == 200
    body = challenge.json()
    assert body["mfa_required"] is True
    assert body["enrolment_required"] is False
    assert body["methods"] == ["totp", "recovery_code"]
    assert body["expires_in"] == settings.auth_mfa_challenge_ttl_seconds
    assert "access_token" not in body
    assert "rudix_refresh_token" not in (challenge.headers.get("set-cookie") or "")

    code = await fresh_code(db_session, user.id, enrolled.secret)
    verified = await mfa_client.post(
        f"{API}/auth/mfa/verify", json={"challenge_token": body["challenge_token"], "code": code}
    )
    assert verified.status_code == 200, verified.text
    session = verified.json()
    assert session["mfa_required"] is False
    assert "rudix_refresh_token=" in (verified.headers.get("set-cookie") or "")
    row = (
        await db_session.execute(
            select(AuthRefreshSession).where(
                AuthRefreshSession.session_id == UUID(session["session_id"])
            )
        )
    ).scalar_one()
    assert row.mfa_verified_at is not None
    assert row.auth_method == "password"
    me = await mfa_client.get(f"{API}/auth/session", headers=bearer(session["access_token"]))
    assert me.status_code == 200
    # Replaying the same challenge token is refused.
    replay = await mfa_client.post(
        f"{API}/auth/mfa/verify",
        json={
            "challenge_token": body["challenge_token"],
            "code": await fresh_code(db_session, user.id, enrolled.secret),
        },
    )
    assert replay.status_code == 400
    assert _code(replay) == "invalid_or_expired_token"


async def test_users_without_a_factor_get_the_unchanged_login_body(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user = await seed_member(db_session)
    response = await login(mfa_client, user)
    assert response.status_code == 200
    body = response.json()
    assert body["mfa_required"] is False
    assert "mfa_enrolment_due_at" not in body
    assert set(body) == {
        "access_token",
        "token_type",
        "expires_in",
        "user_id",
        "email",
        "role",
        "organization_id",
        "organization_name",
        "session_id",
        "mfa_required",
    }


async def test_wrong_codes_exhaust_the_challenge_and_count_failed_logins(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_mfa_max_attempts", 3)
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    token = (await login(mfa_client, user)).json()["challenge_token"]
    for _ in range(3):
        wrong = await mfa_client.post(
            f"{API}/auth/mfa/verify",
            json={"challenge_token": token, "code": wrong_code(enrolled.secret)},
        )
        assert wrong.status_code == 400
        assert _code(wrong) == "invalid_mfa_code"
    exhausted = await mfa_client.post(
        f"{API}/auth/mfa/verify",
        json={
            "challenge_token": token,
            "code": await fresh_code(db_session, user.id, enrolled.secret),
        },
    )
    assert exhausted.status_code == 400
    assert _code(exhausted) == "invalid_or_expired_token"
    refreshed = await db_session.get(User, user.id, populate_existing=True)
    assert refreshed is not None
    assert refreshed.failed_login_attempts == 3


async def test_five_wrong_codes_lock_the_account(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    token = (await login(mfa_client, user)).json()["challenge_token"]
    for _ in range(5):
        await mfa_client.post(
            f"{API}/auth/mfa/verify",
            json={"challenge_token": token, "code": wrong_code(enrolled.secret)},
        )
    locked = await login(mfa_client, user)
    assert locked.status_code == 423


async def _wrong_codes(client: AsyncClient, token: str, secret: str, count: int) -> None:
    for _ in range(count):
        wrong = await client.post(
            f"{API}/auth/mfa/verify",
            json={"challenge_token": token, "code": wrong_code(secret)},
        )
        assert wrong.status_code == 400, wrong.text


async def test_reentering_the_password_does_not_reset_the_mfa_failure_count(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    # Two wrong codes, then the right one: a completed second factor resets the count.
    token = (await login(mfa_client, user)).json()["challenge_token"]
    await _wrong_codes(mfa_client, token, enrolled.secret, 2)
    verified = await mfa_client.post(
        f"{API}/auth/mfa/verify",
        json={
            "challenge_token": token,
            "code": await fresh_code(db_session, user.id, enrolled.secret),
        },
    )
    assert verified.status_code == 200, verified.text
    refreshed = await db_session.get(User, user.id, populate_existing=True)
    assert refreshed is not None and refreshed.failed_login_attempts == 0
    # Wrong codes over two password logins add up: the correct password does not reset them.
    for _ in range(2):
        token = (await login(mfa_client, user)).json()["challenge_token"]
        await _wrong_codes(mfa_client, token, enrolled.secret, 2)
    refreshed = await db_session.get(User, user.id, populate_existing=True)
    assert refreshed is not None and refreshed.failed_login_attempts == 4
    token = (await login(mfa_client, user)).json()["challenge_token"]
    await _wrong_codes(mfa_client, token, enrolled.secret, 1)
    locked = await login(mfa_client, user)
    assert locked.status_code == 423


async def test_challenge_expires(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    token = (await login(mfa_client, user)).json()["challenge_token"]
    later = datetime.now(UTC) + timedelta(seconds=settings.auth_mfa_challenge_ttl_seconds + 5)
    monkeypatch.setattr(one_time_tokens, "clock", lambda: later)
    expired = await mfa_client.post(
        f"{API}/auth/mfa/verify",
        json={
            "challenge_token": token,
            "code": await fresh_code(db_session, user.id, enrolled.secret),
        },
    )
    assert expired.status_code == 400
    assert _code(expired) == "invalid_or_expired_token"


async def test_challenge_is_bound_to_its_user_and_organisation(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org_a = await seed_org(db_session)
    user_a = await seed_member(db_session, organization=org_a)
    user_b = await seed_member(db_session)
    enrolled_a = await signed_in_enrolled(mfa_client, db_session, user_a)
    enrolled_b = await signed_in_enrolled(mfa_client, db_session, user_b)
    token_a = (await login(mfa_client, user_a)).json()["challenge_token"]
    # B's valid code does not open A's challenge.
    cross = await mfa_client.post(
        f"{API}/auth/mfa/verify",
        json={
            "challenge_token": token_a,
            "code": await fresh_code(db_session, user_b.id, enrolled_b.secret),
        },
    )
    assert cross.status_code == 400
    # A second organisation of A does not change the bound one, and losing the bound
    # membership invalidates the challenge.
    org_c = await seed_org(db_session)
    await add_membership(db_session, user_a, org_c, OrganizationRole.admin)
    token_a2 = (await login(mfa_client, user_a)).json()["challenge_token"]
    await db_session.execute(
        OrganizationMember.__table__.delete().where(
            OrganizationMember.user_id == user_a.id,
            OrganizationMember.organization_id == org_a.id,
        )
    )
    await db_session.commit()
    db_session.expunge_all()
    moved = await mfa_client.post(
        f"{API}/auth/mfa/verify",
        json={
            "challenge_token": token_a2,
            "code": await fresh_code(db_session, user_a.id, enrolled_a.secret),
        },
    )
    assert moved.status_code == 400
    assert _code(moved) == "invalid_or_expired_token"


async def test_recovery_code_is_single_use(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    code = enrolled.recovery_codes[0]
    first = await login(mfa_client, user)
    used = await mfa_client.post(
        f"{API}/auth/mfa/verify",
        json={"challenge_token": first.json()["challenge_token"], "recovery_code": code.upper()},
    )
    assert used.status_code == 200, used.text
    second = await login(mfa_client, user)
    reused = await mfa_client.post(
        f"{API}/auth/mfa/verify",
        json={"challenge_token": second.json()["challenge_token"], "recovery_code": code},
    )
    assert reused.status_code == 400
    assert _code(reused) == "invalid_mfa_code"
    both = await mfa_client.post(
        f"{API}/auth/mfa/verify",
        json={
            "challenge_token": second.json()["challenge_token"],
            "recovery_code": enrolled.recovery_codes[1],
            "code": "123456",
        },
    )
    assert both.status_code == 422


async def test_refresh_requires_an_mfa_verified_session_for_enrolled_users(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user = await seed_member(db_session)
    await signed_in_enrolled(mfa_client, db_session, user)
    _, refresh = await seed_session_row(db_session, user, user.organization_id)
    mfa_client.cookies.clear()
    refused = await mfa_client.post(f"{API}/auth/token/refresh", json={"refresh_token": refresh})
    assert refused.status_code == 401
    assert _code(refused) == "mfa_required"
    _, verified_refresh = await seed_session_row(
        db_session, user, user.organization_id, mfa_verified_at=datetime.now(UTC)
    )
    mfa_client.cookies.clear()
    ok = await mfa_client.post(
        f"{API}/auth/token/refresh", json={"refresh_token": verified_refresh}
    )
    assert ok.status_code == 200, ok.text
    rotated = (
        await db_session.execute(
            select(AuthRefreshSession).where(
                AuthRefreshSession.user_id == user.id,
                AuthRefreshSession.revoked_at.is_(None),
                AuthRefreshSession.session_id == UUID(ok.json()["session_id"]),
            )
        )
    ).scalar_one()
    assert rotated.mfa_verified_at is not None


async def test_enrolment_revokes_the_users_other_sessions(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user = await seed_member(db_session)
    first = (await login(mfa_client, user)).json()["access_token"]
    other = (await login(mfa_client, user)).json()["access_token"]
    enrolled = await enrol(mfa_client, db_session, user, first)
    assert (await mfa_client.get(f"{API}/auth/session", headers=bearer(first))).status_code == 200
    assert (await mfa_client.get(f"{API}/auth/session", headers=bearer(other))).status_code == 401
    reasons = (
        (
            await db_session.execute(
                select(AuthRefreshSession.revoked_reason).where(
                    AuthRefreshSession.user_id == user.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert "mfa_enrolled" in reasons
    assert enrolled.recovery_codes


async def test_grace_period_login_carries_the_due_date(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org)
    since = datetime.now(UTC) - timedelta(days=1)
    await require_mfa(db_session, org.id, since=since, grace_days=7)
    response = await login(mfa_client, user)
    assert response.status_code == 200
    body = response.json()
    assert body["mfa_required"] is False
    due = datetime.fromisoformat(body["mfa_enrolment_due_at"].replace("Z", "+00:00"))
    assert abs((due - (since + timedelta(days=7))).total_seconds()) < 2
    status = await mfa_client.get(f"{API}/auth/mfa/status", headers=bearer(body["access_token"]))
    assert status.json()["organization_mfa_required"] is True
    assert status.json()["enrolment_due_at"] is not None
    docs = await mfa_client.get(
        f"{API}/auth/effective-permissions", headers=bearer(body["access_token"])
    )
    assert docs.status_code == 200


async def test_after_grace_login_refresh_and_requests_are_blocked(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org)
    access, refresh = await seed_session_row(db_session, user, org.id)
    await require_mfa(db_session, org.id)

    response = await login(mfa_client, user)
    body = response.json()
    assert body["mfa_required"] is True
    assert body["enrolment_required"] is True
    assert "rudix_refresh_token" not in (response.headers.get("set-cookie") or "")

    mfa_client.cookies.clear()
    refused = await mfa_client.post(f"{API}/auth/token/refresh", json={"refresh_token": refresh})
    assert refused.status_code == 403
    assert _code(refused) == "mfa_enrolment_required"

    blocked = await mfa_client.get(f"{API}/auth/effective-permissions", headers=bearer(access))
    assert blocked.status_code == 403
    assert _code(blocked) == "mfa_enrolment_required"
    # MFA, session, and logout routes stay reachable.
    assert (
        await mfa_client.get(f"{API}/auth/mfa/status", headers=bearer(access))
    ).status_code == 200
    assert (await mfa_client.get(f"{API}/auth/session", headers=bearer(access))).status_code == 200


async def test_organisation_switch_into_the_policy_org_is_blocked(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    home = await seed_org(db_session)
    strict = await seed_org(db_session)
    user = await seed_member(db_session, organization=home)
    await add_membership(db_session, user, strict, OrganizationRole.member)
    await require_mfa(db_session, strict.id)
    session = (await login(mfa_client, user)).json()
    assert session["mfa_required"] is False
    token = session["access_token"]
    ok = await mfa_client.get(f"{API}/auth/effective-permissions", headers=bearer(token))
    assert ok.status_code == 200
    switched = await mfa_client.get(
        f"{API}/auth/effective-permissions",
        headers=bearer(token, **{"x-organization-id": str(strict.id)}),
    )
    assert switched.status_code == 403
    assert _code(switched) == "mfa_enrolment_required"


async def test_enrolment_required_at_login_ends_with_a_session_and_codes(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org)
    await require_mfa(db_session, org.id)
    token = (await login(mfa_client, user)).json()["challenge_token"]
    # The enrolment token is not a challenge token.
    wrong_purpose = await mfa_client.post(
        f"{API}/auth/mfa/verify", json={"challenge_token": token, "code": "123456"}
    )
    assert wrong_purpose.status_code == 400
    started = await mfa_client.post(
        f"{API}/auth/mfa/enrolment/start", json={"challenge_token": token}
    )
    assert started.status_code == 200, started.text
    secret = started.json()["secret"]
    assert started.json()["otpauth_uri"].startswith("otpauth://totp/")
    bad = await mfa_client.post(
        f"{API}/auth/mfa/enrolment/confirm",
        json={"challenge_token": token, "code": wrong_code(secret)},
    )
    assert bad.status_code == 400
    done = await mfa_client.post(
        f"{API}/auth/mfa/enrolment/confirm",
        json={"challenge_token": token, "code": await fresh_code(db_session, user.id, secret)},
    )
    assert done.status_code == 200, done.text
    body = done.json()
    assert len(body["recovery_codes"]) == settings.auth_mfa_recovery_code_count
    assert "rudix_refresh_token=" in (done.headers.get("set-cookie") or "")
    ok = await mfa_client.get(
        f"{API}/auth/effective-permissions", headers=bearer(body["access_token"])
    )
    assert ok.status_code == 200
    reused = await mfa_client.post(
        f"{API}/auth/mfa/enrolment/start", json={"challenge_token": token}
    )
    assert reused.status_code == 400


async def test_sso_sessions_are_not_challenged(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org, password=None)
    access, refresh = await seed_session_row(db_session, user, org.id, auth_method="sso")
    await require_mfa(db_session, org.id)
    ok = await mfa_client.get(f"{API}/auth/effective-permissions", headers=bearer(access))
    assert ok.status_code == 200
    mfa_client.cookies.clear()
    refreshed = await mfa_client.post(f"{API}/auth/token/refresh", json={"refresh_token": refresh})
    assert refreshed.status_code == 200, refreshed.text


async def test_api_key_principal_is_unaffected_by_the_policy(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org, role=OrganizationRole.admin)
    raw = await seed_api_key(db_session, org.id, user, ["documents:read"])
    await require_mfa(db_session, org.id)
    response = await mfa_client.get(f"{API}/documents", headers=bearer(raw))
    assert response.status_code == 200, response.text
    status = await mfa_client.get(f"{API}/auth/mfa/status", headers=bearer(raw))
    assert status.json()["enabled"] is False
    enroll = await mfa_client.post(
        f"{API}/auth/mfa/totp/enroll", headers=bearer(raw), json={"password": PASSWORD}
    )
    assert enroll.status_code == 409


async def test_mfa_disabled_setting_skips_the_challenge(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await seed_member(db_session)
    await signed_in_enrolled(mfa_client, db_session, user)
    monkeypatch.setattr(settings, "auth_mfa_enabled", False)
    response = await login(mfa_client, user)
    assert response.json()["mfa_required"] is False


async def test_logs_never_contain_codes_or_secrets(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    session = await login_enrolled(mfa_client, db_session, enrolled)
    challenge = await login(mfa_client, user)
    await mfa_client.post(
        f"{API}/auth/mfa/verify",
        json={
            "challenge_token": challenge.json()["challenge_token"],
            "recovery_code": enrolled.recovery_codes[2],
        },
    )
    text = caplog.text
    assert enrolled.secret not in text
    assert challenge.json()["challenge_token"] not in text
    for code in enrolled.recovery_codes:
        assert code not in text
        assert code.replace("-", "").upper() not in text
    assert session["access_token"] not in text
