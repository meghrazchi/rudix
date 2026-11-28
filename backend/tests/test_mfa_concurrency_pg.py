"""Concurrent use of one recovery code or one TOTP step succeeds once (PostgreSQL, R09-02)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.passwords import hash_password
from app.core.config import settings
from app.domains.auth.repositories.mfa import MfaRepository
from app.domains.auth.services import totp
from app.domains.auth.services.mfa_service import MfaError, MfaService
from app.interfaces.http.auth_common import _password_hasher
from app.models.mfa import UserMfaFactor, UserMfaRecoveryCode
from app.models.organization import Organization
from app.models.user import User

pytestmark = [pytest.mark.asyncio, pytest.mark.requires_postgres]


async def _seed(factory: async_sessionmaker[AsyncSession]) -> tuple[UUID, UUID, str, list[str]]:
    async with factory() as session:
        org = Organization(name="MFA race", slug=f"mfa-race-{uuid4().hex[:8]}")
        session.add(org)
        await session.flush()
        user = User(
            organization_id=org.id,
            external_auth_id=f"race-{uuid4().hex[:8]}",
            email=f"race-{uuid4().hex[:8]}@example.com",
            hashed_password=hash_password("race-password-1", _password_hasher),
            password_state="active",
        )
        session.add(user)
        await session.flush()
        service = MfaService()
        started = await service.start_enrolment(
            session, user=user, password=None, password_hasher=None, require_password=False
        )
        now = datetime.now(UTC)
        step = totp.time_step(now) - 1
        codes = await service.confirm_enrolment(
            session, user=user, code=totp.code_at(started.secret, step), now=now
        )
        await session.commit()
        return org.id, user.id, started.secret, codes


async def _race(
    factory: async_sessionmaker[AsyncSession],
    attempt: Callable[[AsyncSession], Awaitable[bool]],
) -> list[bool]:
    start = asyncio.Event()

    async def _one() -> bool:
        async with factory() as session:
            await session.connection()
            await start.wait()
            ok = await attempt(session)
            await session.commit()
            return ok

    racers = [asyncio.create_task(_one()) for _ in range(2)]
    await asyncio.sleep(0.05)
    start.set()
    return sorted(await asyncio.gather(*racers))


async def _cleanup(factory: async_sessionmaker[AsyncSession], org_id: UUID, user_id: UUID) -> None:
    async with factory() as session:
        await MfaRepository().delete_factors(session, user_id=user_id)
        await session.execute(delete(User).where(User.id == user_id))
        await session.execute(delete(Organization).where(Organization.id == org_id))
        await session.commit()


async def test_recovery_code_and_totp_step_are_used_once_under_concurrency(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    org_id, user_id, secret, codes = await _seed(pg_session_factory)
    service = MfaService()
    try:

        async def _use(session: AsyncSession, **kwargs: str) -> bool:
            user = await session.get(User, user_id)
            assert user is not None
            try:
                await service.verify_second_factor(
                    session,
                    user=user,
                    code=kwargs.get("code"),
                    recovery_code=kwargs.get("recovery_code"),
                    now=datetime.now(UTC),
                )
            except MfaError:
                return False
            return True

        assert await _race(pg_session_factory, lambda s: _use(s, recovery_code=codes[0])) == [
            False,
            True,
        ]
        step_code = totp.code_at(secret, totp.time_step(datetime.now(UTC)))
        assert await _race(pg_session_factory, lambda s: _use(s, code=step_code)) == [
            False,
            True,
        ]
    finally:
        await _cleanup(pg_session_factory, org_id, user_id)


async def test_concurrent_enrolment_confirmations_activate_once(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as session:
        org = Organization(name="MFA confirm race", slug=f"mfa-confirm-{uuid4().hex[:8]}")
        session.add(org)
        await session.flush()
        user = User(
            organization_id=org.id,
            external_auth_id=f"confirm-{uuid4().hex[:8]}",
            email=f"confirm-{uuid4().hex[:8]}@example.com",
            hashed_password=hash_password("race-password-1", _password_hasher),
            password_state="active",
        )
        session.add(user)
        await session.flush()
        started = await MfaService().start_enrolment(
            session, user=user, password=None, password_hasher=None, require_password=False
        )
        await session.commit()
        org_id, user_id = org.id, user.id
    code = totp.code_at(started.secret, totp.time_step(datetime.now(UTC)))
    service = MfaService()
    try:

        async def _confirm(session: AsyncSession) -> bool:
            racer = await session.get(User, user_id)
            assert racer is not None
            try:
                await service.confirm_enrolment(
                    session, user=racer, code=code, now=datetime.now(UTC)
                )
            except MfaError:
                return False
            return True

        assert await _race(pg_session_factory, _confirm) == [False, True]
        async with pg_session_factory() as session:
            active = await session.scalar(
                select(func.count(UserMfaFactor.id)).where(
                    UserMfaFactor.user_id == user_id, UserMfaFactor.status == "active"
                )
            )
            codes = await session.scalar(
                select(func.count(UserMfaRecoveryCode.id)).where(
                    UserMfaRecoveryCode.user_id == user_id
                )
            )
        assert active == 1
        assert codes == settings.auth_mfa_recovery_code_count
    finally:
        await _cleanup(pg_session_factory, org_id, user_id)
