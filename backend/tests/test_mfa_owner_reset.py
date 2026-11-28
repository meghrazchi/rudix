"""Owner reset of a member's MFA and the operator script (0.9.0, R09-02)."""

from __future__ import annotations

import importlib.util
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from mfa_support import (
    API,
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

from app.auth.step_up import STEP_UP_HEADER
from app.models.auth_session import AuthRefreshSession
from app.models.enums import OrganizationRole
from app.models.mfa import UserMfaFactor, UserMfaRecoveryCode
from app.models.organization_member import OrganizationMember
from app.models.usage import AuditLog
from app.models.user import User

pytestmark = [pytest.mark.asyncio, pytest.mark.both_dialects]

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "reset_user_mfa.py"


@pytest.fixture
def dispatched(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    from app.workers import email_tasks

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(email_tasks, "dispatch_email", lambda **kwargs: calls.append(kwargs))
    return calls


async def _member_id(db_session: AsyncSession, user_id: Any, org_id: Any) -> str:
    member = (
        await db_session.execute(
            select(OrganizationMember.id).where(
                OrganizationMember.user_id == user_id,
                OrganizationMember.organization_id == org_id,
            )
        )
    ).scalar_one()
    return str(member)


async def _active_sessions(db_session: AsyncSession, user_id: Any) -> int:
    rows = (
        (
            await db_session.execute(
                select(AuthRefreshSession.id)
                .where(AuthRefreshSession.user_id == user_id)
                .where(AuthRefreshSession.revoked_at.is_(None))
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    return len(rows)


async def _factor_rows(db_session: AsyncSession, user_id: Any) -> int:
    factors = (
        (await db_session.execute(select(UserMfaFactor.id).where(UserMfaFactor.user_id == user_id)))
        .scalars()
        .all()
    )
    codes = (
        (
            await db_session.execute(
                select(UserMfaRecoveryCode.id).where(UserMfaRecoveryCode.user_id == user_id)
            )
        )
        .scalars()
        .all()
    )
    return len(factors) + len(codes)


async def test_owner_resets_a_members_mfa(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    dispatched: list[dict[str, Any]],
) -> None:
    org = await seed_org(db_session)
    owner = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    member = await seed_member(db_session, organization=org)
    owner_id, member_id_value, org_id = owner.id, member.id, org.id
    enrolled_owner = await signed_in_enrolled(mfa_client, db_session, owner)
    await signed_in_enrolled(mfa_client, db_session, member)
    assert await _active_sessions(db_session, member_id_value) >= 1
    target = await _member_id(db_session, member_id_value, org_id)

    path = f"{API}/team/members/{target}/mfa/reset"
    headers = bearer(enrolled_owner.access_token)
    no_step_up = await mfa_client.post(path, headers=headers, json={"reason": "lost phone"})
    assert no_step_up.status_code == 403
    token = await step_up_token(mfa_client, db_session, enrolled_owner)
    done = await mfa_client.post(
        path, headers={**headers, STEP_UP_HEADER: token}, json={"reason": "lost phone"}
    )
    assert done.status_code == 200, done.text
    assert done.json()["factors_removed"] == 1
    assert await _factor_rows(db_session, member_id_value) == 0
    assert await _active_sessions(db_session, member_id_value) == 0
    audit = (
        (
            await db_session.execute(
                select(AuditLog).where(
                    AuditLog.organization_id == org_id,
                    AuditLog.action == "auth.mfa.reset_by_owner",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(audit) == 1
    assert audit[0].user_id == owner_id
    assert audit[0].metadata_json["target_user_id"] == str(member_id_value)
    assert audit[0].metadata_json["actor"] == "owner"
    assert audit[0].metadata_json["step_up"] is True
    assert dispatched and dispatched[-1]["event_type"] == "security_alert"
    assert dispatched[-1]["template_name"] == "security_alert.html"
    # The member can sign in with the password alone again (no factor left).
    relogin = await login(mfa_client, member)
    assert relogin.json()["mfa_required"] is False


async def test_admin_cannot_reset(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    admin = await seed_member(db_session, organization=org, role=OrganizationRole.admin)
    member = await seed_member(db_session, organization=org)
    target = await _member_id(db_session, member.id, org.id)
    token = (await login(mfa_client, admin)).json()["access_token"]
    response = await mfa_client.post(
        f"{API}/team/members/{target}/mfa/reset", headers=bearer(token), json={"reason": "x-y-z"}
    )
    assert response.status_code == 403


async def test_cross_organisation_member_is_not_found_and_self_is_refused(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    dispatched: list[dict[str, Any]],
) -> None:
    org = await seed_org(db_session)
    other_org = await seed_org(db_session)
    owner = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    outsider = await seed_member(db_session, organization=other_org)
    outsider_member = await _member_id(db_session, outsider.id, other_org.id)
    own_member = await _member_id(db_session, owner.id, org.id)
    token = (await login(mfa_client, owner)).json()["access_token"]
    cross = await mfa_client.post(
        f"{API}/team/members/{outsider_member}/mfa/reset",
        headers=bearer(token),
        json={"reason": "not mine"},
    )
    assert cross.status_code == 404
    missing = await mfa_client.post(
        f"{API}/team/members/{uuid4()}/mfa/reset", headers=bearer(token), json={"reason": "gone"}
    )
    assert missing.status_code == 404
    garbage = await mfa_client.post(
        f"{API}/team/members/not-a-uuid/mfa/reset", headers=bearer(token), json={"reason": "bad"}
    )
    assert garbage.status_code == 404
    self_reset = await mfa_client.post(
        f"{API}/team/members/{own_member}/mfa/reset", headers=bearer(token), json={"reason": "mine"}
    )
    assert self_reset.status_code == 409
    assert not dispatched


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("reset_user_mfa", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_operator_script_resets_a_sole_owner(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    dispatched: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = _load_script()
    org = await seed_org(db_session)
    owner = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    owner_id, org_id, email = owner.id, org.id, owner.email
    await signed_in_enrolled(mfa_client, db_session, owner)

    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    lines: list[str] = []
    short = script.parse_args(["--email", email, "--reason", "x"])
    assert await script.run(short, session_factory=factory, out=lines.append) == 2
    unknown = script.parse_args(["--email", "nobody@example.com", "--reason", "lost"])
    assert await script.run(unknown, session_factory=factory, out=lines.append) == 1
    dry = script.parse_args(["--email", email, "--reason", "lost device"])
    assert await script.run(dry, session_factory=factory, out=lines.append) == 0
    assert "Dry run" in lines[-1]
    assert await _factor_rows(db_session, owner_id) > 0
    real = script.parse_args(["--email", email, "--reason", "lost device", "--confirm"])
    assert await script.run(real, session_factory=factory, out=lines.append) == 0
    assert await _factor_rows(db_session, owner_id) == 0
    assert await _active_sessions(db_session, owner_id) == 0
    audit = (
        await db_session.execute(
            select(AuditLog).where(
                AuditLog.organization_id == org_id, AuditLog.action == "auth.mfa.reset_by_owner"
            )
        )
    ).scalar_one()
    assert audit.user_id is None
    assert audit.metadata_json["actor"] == "operator-script"
    assert dispatched

    # A user row without any organisation (not storable on PostgreSQL, where the column is
    # NOT NULL): the script refuses instead of writing an audit row nowhere.
    orphan = User(id=uuid4(), organization_id=None, email="orphan@example.com")
    orphan.memberships = []

    async def _orphan(*_args: Any, **_kwargs: Any) -> User:
        return orphan

    monkeypatch.setattr(script.AuthRepository, "get_user_by_email", _orphan)
    no_org = script.parse_args(["--email", orphan.email, "--reason", "lost", "--confirm"])
    assert await script.run(no_org, session_factory=factory, out=lines.append) == 1
    assert "no organisation" in lines[-1]
