"""MFA service guards and challenge-token edge cases (coverage round 2)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from mfa_support import PASSWORD, fresh_code, seed_member, seed_org
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
from app.domains.auth.services import lockout, mfa_challenge, one_time_tokens
from app.domains.auth.services.mfa_service import MfaError, MfaService
from app.interfaces.http.auth_common import _password_hasher

pytestmark = [pytest.mark.asyncio, pytest.mark.both_dialects]

service = MfaService()


async def enrolled_user(db: AsyncSession) -> tuple[object, str]:
    user = await seed_member(db)
    started = await service.start_enrolment(
        db, user=user, password=PASSWORD, password_hasher=_password_hasher
    )
    code = await fresh_code(db, user.id, started.secret)
    await service.confirm_enrolment(db, user=user, code=code, now=datetime.now(UTC))
    await db.commit()
    return user, started.secret


async def test_enrolment_is_refused_when_mfa_is_disabled(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await seed_member(db_session)
    monkeypatch.setattr(settings, "auth_mfa_enabled", False)
    with pytest.raises(MfaError) as raised:
        await service.start_enrolment(
            db_session, user=user, password=PASSWORD, password_hasher=_password_hasher
        )
    assert raised.value.code == "mfa_disabled" and raised.value.status_code == 409


async def test_second_enrolment_is_refused(db_session: AsyncSession) -> None:
    user, _ = await enrolled_user(db_session)
    with pytest.raises(MfaError) as raised:
        await service.start_enrolment(
            db_session,
            user=user,  # type: ignore[arg-type]
            password=PASSWORD,
            password_hasher=_password_hasher,
        )
    assert raised.value.code == "mfa_already_enrolled" and raised.value.status_code == 409


async def test_authenticated_enrolment_needs_a_password(db_session: AsyncSession) -> None:
    passwordless = await seed_member(db_session, password=None)
    with pytest.raises(MfaError) as unset:
        await service.start_enrolment(
            db_session, user=passwordless, password="x", password_hasher=_password_hasher
        )
    assert unset.value.code == "password_required" and unset.value.status_code == 409
    member = await seed_member(db_session)
    with pytest.raises(MfaError) as wrong:
        await service.start_enrolment(
            db_session, user=member, password="not-the-password", password_hasher=_password_hasher
        )
    assert wrong.value.code == "invalid_password" and wrong.value.status_code == 400
    # Login-time enrolment skips the password check.
    started = await service.start_enrolment(
        db_session,
        user=passwordless,
        password=None,
        password_hasher=_password_hasher,
        require_password=False,
    )
    assert started.secret and started.otpauth_uri.startswith("otpauth://")


async def test_verification_and_recovery_codes_need_an_enrolled_factor(
    db_session: AsyncSession,
) -> None:
    user = await seed_member(db_session)
    with pytest.raises(MfaError) as verify:
        await service.verify_second_factor(
            db_session, user=user, code="123456", recovery_code=None, now=datetime.now(UTC)
        )
    assert verify.value.code == "mfa_not_enrolled" and verify.value.status_code == 409
    with pytest.raises(MfaError) as regenerate:
        await service.regenerate_codes(db_session, user_id=user.id)
    assert regenerate.value.code == "mfa_not_enrolled"


async def test_regenerating_codes_replaces_the_old_ones(db_session: AsyncSession) -> None:
    user, secret = await enrolled_user(db_session)
    codes = await service.regenerate_codes(db_session, user_id=user.id)  # type: ignore[attr-defined]
    assert codes and len(set(codes)) == len(codes)
    result = await service.verify_second_factor(
        db_session,
        user=user,  # type: ignore[arg-type]
        code=None,
        recovery_code=codes[0],
        now=datetime.now(UTC),
    )
    assert result.method == "recovery_code"
    assert secret


async def issue_challenge(db: AsyncSession, user: object, organization_id: object) -> str:
    return await one_time_tokens.issue(
        db,
        purpose=OneTimeTokenPurpose.mfa_challenge,
        user_id=user.id,  # type: ignore[attr-defined]
        organization_id=organization_id,  # type: ignore[arg-type]
        ttl_seconds=300,
    )


async def test_challenge_requires_an_active_user_with_a_matching_membership(
    db_session: AsyncSession,
) -> None:
    purpose = OneTimeTokenPurpose.mfa_challenge
    user = await seed_member(db_session)
    org_id = user.organization_id
    raw = await issue_challenge(db_session, user, org_id)
    ctx = await mfa_challenge.load_challenge(db_session, raw_token=raw, purpose=purpose)
    assert ctx.user.id == user.id and ctx.membership.organization_id == org_id

    # A token bound to an organisation the user is not a member of is rejected.
    stranger_org = await seed_org(db_session)
    foreign = await issue_challenge(db_session, user, stranger_org.id)
    with pytest.raises(MfaError) as no_membership:
        await mfa_challenge.load_challenge(db_session, raw_token=foreign, purpose=purpose)
    assert no_membership.value.code == "invalid_or_expired_token"

    # A deactivated user is rejected even with a live token.
    inactive = await seed_member(db_session)
    token = await issue_challenge(db_session, inactive, inactive.organization_id)
    inactive.is_active = False
    await db_session.commit()
    with pytest.raises(MfaError) as deactivated:
        await mfa_challenge.load_challenge(db_session, raw_token=token, purpose=purpose)
    assert deactivated.value.code == "invalid_or_expired_token"

    # Unknown tokens fail the same way.
    with pytest.raises(MfaError) as unknown:
        await mfa_challenge.load_challenge(db_session, raw_token="nope" * 8, purpose=purpose)
    assert unknown.value.status_code == 400


async def test_a_locked_account_cannot_continue_a_challenge(db_session: AsyncSession) -> None:
    user = await seed_member(db_session)
    raw = await issue_challenge(db_session, user, user.organization_id)
    for _ in range(lockout.MAX_FAILED_ATTEMPTS):
        lockout.register_failed_attempt(user)
    await db_session.commit()
    with pytest.raises(MfaError) as raised:
        await mfa_challenge.load_challenge(
            db_session, raw_token=raw, purpose=OneTimeTokenPurpose.mfa_challenge
        )
    assert raised.value.code == "account_locked" and raised.value.status_code == 423


async def test_a_challenge_token_used_concurrently_is_rejected(db_session: AsyncSession) -> None:
    purpose = OneTimeTokenPurpose.mfa_challenge
    user = await seed_member(db_session)
    raw = await issue_challenge(db_session, user, user.organization_id)
    ctx = await mfa_challenge.load_challenge(db_session, raw_token=raw, purpose=purpose)
    await mfa_challenge._consume(db_session, ctx=ctx, raw_token=raw, purpose=purpose)
    with pytest.raises(MfaError) as raised:
        await mfa_challenge._consume(db_session, ctx=ctx, raw_token=raw, purpose=purpose)
    assert raised.value.code == "invalid_or_expired_token"
