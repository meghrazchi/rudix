"""Email verification and password reset (0.9.0, A1, R09-01)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients import redis_client as redis_module
from app.core.config import Environment, RateLimitRedisFailureMode, settings
from app.domains.auth.schemas.account import (
    InvalidTokenErrorResponse,
    PasswordPolicyErrorResponse,
)
from app.domains.auth.services import account_recovery_service as recovery
from app.domains.auth.services import one_time_tokens
from app.domains.email.providers.capture import CaptureEmailProvider, CaptureProviderNotAllowed
from app.domains.email.providers.factory import build_email_provider
from app.domains.team.services.invitation_service import (
    generate_invite_token,
    hash_invite_token,
    invite_expires_at,
)
from app.interfaces.http import auth as auth_routes
from app.models.auth_one_time_token import AuthOneTimeToken
from app.models.email import EmailDeliveryLog
from app.models.organization_invitation import OrganizationInvitation
from app.models.usage import AuditLog
from app.models.user import User
from app.workers import account_tasks
from tests.account_email_support import published  # noqa: F401 - fixture
from tests.account_recovery_support import (
    NEW_PASSWORD,
    PASSWORD,
    CapturingProvider,
    Enqueued,
    account_client,  # noqa: F401 - fixture
    email_service,
    enqueued,  # noqa: F401 - fixture
    login,
    mint_token,
    provider,  # noqa: F401 - fixture
    refresh_cookie,
    seed_user,
    without_request_id,
)
from tests.redis_fakes import FakeRedis

API = "/api/v1/auth"

# Token consumption, session revocation, and RLS-bound writes also run on PostgreSQL.
pytestmark = pytest.mark.both_dialects


# ── forgot-password / resend-verification: one answer for every address ────────


@pytest.mark.parametrize(
    ("path", "task_name"),
    [
        ("forgot-password", "auth.account.send_password_reset"),
        ("resend-verification", "auth.account.send_verification"),
    ],
)
async def test_mail_requests_answer_identically_for_every_address(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    enqueued: Enqueued,  # noqa: F811
    path: str,
    task_name: str,
) -> None:
    existing = await seed_user(db_session)
    inactive = await seed_user(db_session, is_active=False)
    sso_only = await seed_user(db_session, password=None, provisioned_by="scim")
    addresses = [existing.email, "nobody@example.com", inactive.email, sso_only.email]

    bodies = []
    for address in addresses:
        response = await account_client.post(f"{API}/{path}", json={"email": address})
        assert response.status_code == 202
        bodies.append(response.json())
    assert bodies == [{"accepted": True}] * 4
    assert [name for name, _ in enqueued.calls] == [task_name] * 4
    # The task carries the address and a short hash, never a token.
    for (_, kwargs), address in zip(enqueued.calls, addresses, strict=True):
        assert kwargs["email"] == address.lower()
        assert kwargs["email_hash"] == recovery.short_email_hash(address)
        assert set(kwargs) == {"email", "email_hash", "ip"}


async def test_mail_request_still_202_when_enqueue_fails(
    account_client: AsyncClient,  # noqa: F811
    enqueued: Enqueued,  # noqa: F811
) -> None:
    enqueued.fail = True
    response = await account_client.post(f"{API}/forgot-password", json={"email": "a@b.example"})
    assert response.status_code == 202
    assert response.json() == {"accepted": True}
    assert len(enqueued.calls) == 1


async def test_mail_request_rejects_a_non_address(
    account_client: AsyncClient,  # noqa: F811
    enqueued: Enqueued,  # noqa: F811
) -> None:
    response = await account_client.post(f"{API}/forgot-password", json={"email": "not-email"})
    assert response.status_code == 422
    assert enqueued.calls == []


@pytest.fixture
def limits_on(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setattr(redis_module, "redis_client", fake)
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "environment", Environment.test)
    monkeypatch.setattr(settings, "rate_limit_disable_in_test", False)
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", RateLimitRedisFailureMode.open)
    return fake


async def test_per_email_limit_is_keyed_by_hash_for_known_and_unknown(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    enqueued: Enqueued,  # noqa: F811
    limits_on: FakeRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "rate_limit_auth_recovery_email_requests", 2)
    existing = await seed_user(db_session)
    responses: dict[str, list[Any]] = {}
    for address in (existing.email, "ghost@example.com"):
        statuses = []
        for _ in range(3):
            response = await account_client.post(f"{API}/forgot-password", json={"email": address})
            statuses.append(response.status_code)
        responses[address] = statuses
        last = without_request_id(response.json())
        assert last["error"]["code"] == "rate_limit_exceeded"
        assert int(response.headers["Retry-After"]) > 0
    assert responses[existing.email] == responses["ghost@example.com"] == [202, 202, 429]
    assert len(enqueued.calls) == 4
    store = limits_on.keyspace
    keys = " ".join([*store.strings, *store.hashes, *store.sets, *store.zsets, *store.lists])
    assert existing.email not in keys and "ghost@example.com" not in keys
    assert recovery.email_hash(existing.email) in keys


async def test_per_ip_limit(
    account_client: AsyncClient,  # noqa: F811
    enqueued: Enqueued,  # noqa: F811
    limits_on: FakeRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "rate_limit_auth_recovery_ip_requests", 2)
    statuses = []
    for index in range(3):
        response = await account_client.post(
            f"{API}/resend-verification",
            json={"email": f"person{index}@example.com"},
            headers={"X-Forwarded-For": "198.51.100.7"},
        )
        statuses.append(response.status_code)
    assert statuses == [202, 202, 429]
    other_ip = await account_client.post(
        f"{API}/resend-verification",
        json={"email": "person9@example.com"},
        headers={"X-Forwarded-For": "198.51.100.8"},
    )
    assert other_ip.status_code == 202
    assert len(enqueued.calls) == 3


# ── worker: eligibility, caps, and token hygiene ──────────────────────────────


async def test_worker_sends_reset_and_keeps_the_token_out_of_storage_and_logs(
    db_session: AsyncSession,
    provider: CapturingProvider,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    user = await seed_user(db_session)
    caplog.set_level(logging.DEBUG)
    raw = await mint_token(db_session, provider, user)

    message = provider.messages[-1]
    assert message.to_address == user.email
    assert f"/reset-password#token={raw}" in message.html_body
    rows = (await db_session.execute(select(AuthOneTimeToken))).scalars().all()
    assert len(rows) == 1
    assert rows[0].token_hash == one_time_tokens.hash_token(raw)
    assert raw not in repr(rows[0].metadata_json) and rows[0].created_ip == "203.0.113.5"
    logs = (await db_session.execute(select(EmailDeliveryLog))).scalars().all()
    assert [log.event_type for log in logs] == ["password_reset"]
    for log in logs:
        assert raw not in " ".join(str(value) for value in vars(log).values())
    captured = capsys.readouterr()
    assert raw not in caplog.text and raw not in captured.out and raw not in captured.err
    # The account events log a short hash; the address appears only in EmailService's own
    # delivery log line (F251 behaviour).
    account_lines = [r.getMessage() for r in caplog.records if r.name == "events.auth.account"]
    assert account_lines and not any(user.email in line for line in account_lines)


@pytest.mark.parametrize(
    ("kwargs", "reset"),
    [
        ({"is_active": False}, True),
        ({"password": None, "provisioned_by": "scim"}, True),
        ({"password": None}, True),
        ({"is_active": False}, False),
        ({"provisioned_by": "scim"}, False),
        ({"verified": True}, False),
    ],
)
async def test_worker_skips_ineligible_accounts(
    db_session: AsyncSession,
    provider: CapturingProvider,  # noqa: F811
    kwargs: dict[str, Any],
    reset: bool,
) -> None:
    user = await seed_user(db_session, **kwargs)
    send = recovery.send_password_reset if reset else recovery.send_verification
    outcome = await send(
        db_session, email=user.email, ip=None, email_service=email_service(provider)
    )
    assert outcome == "skipped"
    unknown = await send(
        db_session, email="unknown@example.com", ip=None, email_service=email_service(provider)
    )
    assert unknown == "skipped"
    assert provider.messages == []
    assert (await db_session.execute(select(AuthOneTimeToken))).scalars().all() == []


async def test_worker_cap_and_revocation_of_older_tokens(
    db_session: AsyncSession,
    provider: CapturingProvider,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "rate_limit_auth_recovery_email_requests", 2)
    user = await seed_user(db_session)
    first = await mint_token(db_session, provider, user)
    second = await mint_token(db_session, provider, user)
    third = await recovery.send_password_reset(
        db_session, email=user.email, ip=None, email_service=email_service(provider)
    )
    assert third == "skipped"
    assert len(provider.messages) == 2
    # A newer link revokes the older one.
    assert (
        await one_time_tokens.consume(db_session, purpose="password_reset", raw_token=first) is None
    )
    assert second != first


async def test_worker_reports_a_failed_send(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "email_enabled", False)
    user = await seed_user(db_session)
    outcome = await recovery.send_verification(
        db_session, email=user.email, ip=None, email_service=email_service(CapturingProvider())
    )
    assert outcome == "failed"


def test_worker_task_wrapper_runs_each_purpose(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    async def fake_run(*, email: str, ip: str | None, purpose: str) -> str:
        calls.append({"email": email, "ip": ip, "purpose": purpose})
        return "skipped"

    monkeypatch.setattr(account_tasks, "run_account_mail", fake_run)
    assert account_tasks.send_password_reset_task.run(email="a@b.example", ip="1.2.3.4") == {
        "outcome": "skipped"
    }
    assert account_tasks.send_verification_task.run(email="c@d.example") == {"outcome": "skipped"}
    assert [call["purpose"] for call in calls] == ["password_reset", "email_verification"]


async def test_run_account_mail_uses_the_users_home_organisation(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    user = await seed_user(db_session)
    factory = async_sessionmaker(bind=db_session.bind, expire_on_commit=False)
    monkeypatch.setattr(account_tasks, "SessionLocal", factory)
    bound: list[object] = []

    async def fake_send(session: AsyncSession, *, email: str, ip: str | None) -> str:
        from app.db.tenant_context import get_current_tenant_id

        bound.append(get_current_tenant_id())
        return "sent"

    monkeypatch.setattr(recovery, "send_password_reset", fake_send)
    outcome = await account_tasks.run_account_mail(
        email=user.email, ip=None, purpose="password_reset"
    )
    assert outcome == "sent"
    assert bound == [user.organization_id]


# ── reset-password ────────────────────────────────────────────────────────────


async def test_reset_password_success_revokes_every_session(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    provider: CapturingProvider,  # noqa: F811
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await seed_user(db_session)
    first_login = await login(account_client, user.email, PASSWORD)
    assert first_login.status_code == 200
    old_access = first_login.json()["access_token"]
    old_refresh = refresh_cookie(first_login)
    assert (
        await account_client.get(
            f"{API}/session", headers={"Authorization": f"Bearer {old_access}"}
        )
    ).status_code == 200

    raw = await mint_token(db_session, provider, user)
    response = await account_client.post(
        f"{API}/reset-password", json={"token": raw, "new_password": NEW_PASSWORD}
    )
    assert response.status_code == 200
    assert response.json() == {"reset": True}

    refreshed = await account_client.post(
        f"{API}/token/refresh", cookies={"rudix_refresh_token": old_refresh}
    )
    assert refreshed.status_code == 401
    old_session = await account_client.get(
        f"{API}/session", headers={"Authorization": f"Bearer {old_access}"}
    )
    assert old_session.status_code == 401
    assert (await login(account_client, user.email, PASSWORD)).status_code == 401
    assert (await login(account_client, user.email, NEW_PASSWORD)).status_code == 200

    await db_session.refresh(user)
    assert user.password_state == "active" and user.failed_login_attempts == 0
    actions = [row.action for row in (await db_session.execute(select(AuditLog))).scalars()]
    assert "auth.password.reset.completed" in actions
    assert [call["kind"] for call in published] == ["password_changed"]
    assert published[0]["user_id"] == str(user.id)
    assert raw not in str(published)

    replay = await account_client.post(
        f"{API}/reset-password", json={"token": raw, "new_password": "yet-another-pass-3"}
    )
    assert replay.status_code == 400
    assert replay.json()["detail"]["code"] == "invalid_or_expired_token"


async def test_reset_revokes_other_outstanding_reset_tokens(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await seed_user(db_session)
    spare = await one_time_tokens.issue(
        db_session,
        purpose="password_reset",
        user_id=user.id,
        organization_id=user.organization_id,
        ttl_seconds=600,
    )
    used = await one_time_tokens.issue(
        db_session,
        purpose="password_reset",
        user_id=user.id,
        organization_id=user.organization_id,
        ttl_seconds=600,
    )
    await db_session.commit()
    ok = await account_client.post(
        f"{API}/reset-password", json={"token": used, "new_password": NEW_PASSWORD}
    )
    assert ok.status_code == 200
    spare_use = await account_client.post(
        f"{API}/reset-password", json={"token": spare, "new_password": "another-password-9"}
    )
    assert spare_use.status_code == 400


async def test_invalid_tokens_share_one_body(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    provider: CapturingProvider,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await seed_user(db_session)
    verification = await mint_token(db_session, provider, user, reset=False)
    expiring = await mint_token(db_session, provider, user)

    real_clock = one_time_tokens.clock
    monkeypatch.setattr(one_time_tokens, "clock", lambda: real_clock() + timedelta(seconds=3600))
    bodies = []
    for token in ("never-issued", verification, expiring):
        response = await account_client.post(
            f"{API}/reset-password", json={"token": token, "new_password": NEW_PASSWORD}
        )
        assert response.status_code == 400
        bodies.append(without_request_id(response.json()))
    assert bodies[0] == bodies[1] == bodies[2]
    assert bodies[0]["detail"] == {
        "code": "invalid_or_expired_token",
        "message": "This link is invalid or has expired.",
    }
    # The OpenAPI model describes the served envelope, not only the nested body.
    served = InvalidTokenErrorResponse.model_validate(response.json())
    assert served.error.code == "invalid_or_expired_token"
    await db_session.refresh(user)
    assert user.email_verified_at is None


async def test_policy_failure_is_422_and_keeps_the_link_usable(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    provider: CapturingProvider,  # noqa: F811
    published: list[dict[str, Any]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_password_breach_check", "local_list")
    user = await seed_user(db_session)
    raw = await mint_token(db_session, provider, user)
    for weak, expected in (("Zx9#qv", ["too_short"]), ("password", ["breached"])):
        response = await account_client.post(
            f"{API}/reset-password", json={"token": raw, "new_password": weak}
        )
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["code"] == "password_policy_failed"
        assert detail["violations"] == expected
        assert detail["policy"]["min_length"] == 8
        assert "Zx9#qv" not in response.text  # the submitted password is never echoed
        served = PasswordPolicyErrorResponse.model_validate(response.json())
        assert served.error.code == "password_policy_failed"
        assert served.detail.violations == expected
    ok = await account_client.post(
        f"{API}/reset-password", json={"token": raw, "new_password": NEW_PASSWORD}
    )
    assert ok.status_code == 200


async def test_token_only_changes_its_own_user_across_organisations(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    provider: CapturingProvider,  # noqa: F811
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user_a = await seed_user(db_session)
    user_b = await seed_user(db_session)
    assert user_a.organization_id != user_b.organization_id
    raw = await mint_token(db_session, provider, user_a)
    response = await account_client.post(
        f"{API}/reset-password", json={"token": raw, "new_password": NEW_PASSWORD}
    )
    assert response.status_code == 200
    assert (await login(account_client, user_b.email, PASSWORD)).status_code == 200
    assert (await login(account_client, user_b.email, NEW_PASSWORD)).status_code == 401
    audit = (
        await db_session.execute(
            select(AuditLog).where(AuditLog.action == "auth.password.reset.completed")
        )
    ).scalar_one()
    assert audit.organization_id == user_a.organization_id
    assert audit.user_id == user_a.id


async def test_reset_for_a_deactivated_user_is_rejected(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    provider: CapturingProvider,  # noqa: F811
) -> None:
    user = await seed_user(db_session)
    raw = await mint_token(db_session, provider, user)
    user.is_active = False
    await db_session.commit()
    response = await account_client.post(
        f"{API}/reset-password", json={"token": raw, "new_password": NEW_PASSWORD}
    )
    assert response.status_code == 400


# ── verify-email ─────────────────────────────────────────────────────────────


async def test_verify_email_success_replay_and_expiry(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    provider: CapturingProvider,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await seed_user(db_session)
    raw = await mint_token(db_session, provider, user, reset=False)
    assert "/verify-email#token=" in provider.messages[-1].html_body
    response = await account_client.post(f"{API}/verify-email", json={"token": raw})
    assert response.status_code == 200
    assert response.json() == {"verified": True}
    await db_session.refresh(user)
    assert user.email_verified_at is not None
    actions = [row.action for row in (await db_session.execute(select(AuditLog))).scalars()]
    assert "auth.email.verified" in actions

    replay = await account_client.post(f"{API}/verify-email", json={"token": raw})
    assert replay.status_code == 400
    assert replay.json()["detail"]["code"] == "invalid_or_expired_token"

    other = await seed_user(db_session)
    expiring = await mint_token(db_session, provider, other, reset=False)
    real_clock = one_time_tokens.clock
    monkeypatch.setattr(
        one_time_tokens,
        "clock",
        lambda: (
            real_clock() + timedelta(seconds=settings.auth_email_verification_token_ttl_seconds + 1)
        ),
    )
    expired = await account_client.post(f"{API}/verify-email", json={"token": expiring})
    assert expired.status_code == 400
    reset_token_as_verification = await account_client.post(
        f"{API}/verify-email", json={"token": "unknown-token"}
    )
    assert without_request_id(expired.json()) == without_request_id(
        reset_token_as_verification.json()
    )


# ── login: timing and verification enforcement ────────────────────────────────


async def test_login_verifies_a_dummy_hash_for_unknown_and_passwordless_users(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    real_verify = auth_routes.verify_password

    def spy(password: str, hashed: str, hasher: Any) -> bool:
        calls.append(hashed)
        return real_verify(password, hashed, hasher)

    monkeypatch.setattr(auth_routes, "verify_password", spy)
    unknown = await login(account_client, "nobody@example.com", PASSWORD)
    assert unknown.status_code == 401
    passwordless = await seed_user(db_session, password=None)
    no_password = await login(account_client, passwordless.email, PASSWORD)
    assert no_password.status_code == 401
    assert unknown.json()["detail"] == no_password.json()["detail"] == "Invalid email or password"
    assert calls == [auth_routes._DUMMY_PASSWORD_HASH, auth_routes._DUMMY_PASSWORD_HASH]
    assert calls[0].startswith("$argon2id$")


@pytest.fixture
def enforcement(monkeypatch: pytest.MonkeyPatch) -> datetime:
    enforced_from = datetime.now(UTC) - timedelta(days=1)
    monkeypatch.setattr(settings, "auth_email_verification_required", True)
    monkeypatch.setattr(settings, "auth_email_verification_enforced_from", enforced_from)
    return enforced_from


async def test_verification_enforcement_blocks_new_unverified_users(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    enforcement: datetime,
) -> None:
    user = await seed_user(db_session)
    wrong = await login(account_client, user.email, "wrong-password-0")
    assert wrong.status_code == 401
    response = await login(account_client, user.email, PASSWORD)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "email_not_verified"
    assert "set-cookie" not in response.headers
    actions = [row.action for row in (await db_session.execute(select(AuditLog))).scalars()]
    assert "auth.login.blocked" in actions

    user.email_verified_at = datetime.now(UTC)
    await db_session.commit()
    assert (await login(account_client, user.email, PASSWORD)).status_code == 200


async def test_verification_enforcement_grandfathers_and_exempts_identity_providers(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    enforcement: datetime,
) -> None:
    legacy = await seed_user(db_session, created_at=enforcement - timedelta(days=30))
    scim = await seed_user(db_session, provisioned_by="scim")
    assert (await login(account_client, legacy.email, PASSWORD)).status_code == 200
    assert (await login(account_client, scim.email, PASSWORD)).status_code == 200


async def test_verification_enforcement_off_by_default(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    assert settings.auth_email_verification_required is False
    user = await seed_user(db_session)
    assert (await login(account_client, user.email, PASSWORD)).status_code == 200


def test_verification_blocks_login_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    enforced = datetime(2026, 12, 1, tzinfo=UTC)
    user = User(email="x@example.com", external_auth_id="x", provisioned_by="manual")
    user.created_at = datetime(2026, 12, 2)  # naive timestamps (SQLite) are UTC
    monkeypatch.setattr(settings, "auth_email_verification_required", True)
    monkeypatch.setattr(settings, "auth_email_verification_enforced_from", None)
    assert recovery.verification_blocks_login(user) is False
    monkeypatch.setattr(settings, "auth_email_verification_enforced_from", enforced)
    assert recovery.verification_blocks_login(user) is True
    user.created_at = None  # type: ignore[assignment]
    assert recovery.verification_blocks_login(user) is False


# ── invitation accept ────────────────────────────────────────────────────────


async def _invitation(db_session: AsyncSession, user: User) -> str:
    token = generate_invite_token()
    db_session.add(
        OrganizationInvitation(
            organization_id=user.organization_id,
            email=user.email,
            role="member",
            token_hash=hash_invite_token(token),
            status="pending",
            expires_at=invite_expires_at(),
        )
    )
    await db_session.commit()
    return token


async def test_invitation_accept_keeps_an_active_password(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user = await seed_user(db_session)
    token = await _invitation(db_session, user)
    response = await account_client.post(
        "/api/v1/team/invitations/accept", json={"token": token, "password": "attacker-chosen-1"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["accepted"] is True
    assert body["existing_account"] is True
    assert body["password_set"] is False
    assert (await login(account_client, user.email, PASSWORD)).status_code == 200
    assert (await login(account_client, user.email, "attacker-chosen-1")).status_code == 401
    await db_session.refresh(user)
    assert user.email_verified_at is not None


async def test_invitation_accept_sets_password_with_policy_and_verifies(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_password_breach_check", "local_list")
    user = await seed_user(db_session, password=None)
    token = await _invitation(db_session, user)
    weak = await account_client.post(
        "/api/v1/team/invitations/accept", json={"token": token, "password": "password"}
    )
    assert weak.status_code == 422
    assert weak.json()["detail"]["violations"] == ["breached"]
    ok = await account_client.post(
        "/api/v1/team/invitations/accept", json={"token": token, "password": NEW_PASSWORD}
    )
    assert ok.status_code == 200
    assert ok.json()["existing_account"] is False and ok.json()["password_set"] is True
    await db_session.refresh(user)
    assert user.email_verified_at is not None
    assert (await login(account_client, user.email, NEW_PASSWORD)).status_code == 200


async def test_invitation_accept_is_rate_limited_per_ip(
    account_client: AsyncClient,  # noqa: F811
    limits_on: FakeRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "rate_limit_auth_invitation_accept_ip_requests", 2)
    statuses = []
    for _ in range(3):
        response = await account_client.post(
            "/api/v1/team/invitations/accept", json={"token": "x" * 40}
        )
        statuses.append(response.status_code)
    assert statuses == [404, 404, 429]


# ── change-password keeps its messages and adds the policy ────────────────────


async def test_change_password_uses_the_policy(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await seed_user(db_session)
    session = await login(account_client, user.email, PASSWORD)
    headers = {"Authorization": f"Bearer {session.json()['access_token']}"}

    async def change(new_password: str) -> Any:
        return await account_client.post(
            "/api/v1/security/change-password",
            headers=headers,
            json={
                "current_password": PASSWORD,
                "new_password": new_password,
                "confirm_new_password": new_password,
            },
        )

    short = await change("short")
    assert short.status_code == 422
    assert short.json()["detail"] == "New password must be at least 8 characters."
    long = await change("x" * 129)
    assert long.json()["detail"] == "New password must not exceed 128 characters."
    monkeypatch.setattr(settings, "auth_password_breach_check", "local_list")
    breached = await change("password1")
    assert breached.status_code == 422
    assert breached.json()["detail"]["violations"] == ["breached"]
    assert (await change(NEW_PASSWORD)).status_code == 204


# ── capture provider ─────────────────────────────────────────────────────────


async def test_capture_provider_writes_json_and_is_refused_in_production(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from app.domains.email.providers.base import EmailMessage

    captured = CaptureEmailProvider(str(tmp_path / "outbox"), environment=Environment.test)
    assert captured.provider_name == "capture"
    result = await captured.send(
        EmailMessage(
            to_address="to@example.com",
            subject="Hello",
            html_body="<p>body</p>",
            from_address="noreply@example.com",
            from_name="Rudix",
        )
    )
    assert result.success is True
    files = list((tmp_path / "outbox").glob("*.json"))
    assert len(files) == 1
    payload = json.loads(files[0].read_text())
    assert set(payload) == {"to", "subject", "html", "text", "created_at"}
    assert payload["to"] == "to@example.com"

    for environment in (Environment.production, Environment.staging):
        with pytest.raises(CaptureProviderNotAllowed):
            CaptureEmailProvider(str(tmp_path), environment=environment)

    monkeypatch.setattr(settings, "email_provider", "capture")
    monkeypatch.setattr(settings, "email_capture_dir", str(tmp_path / "factory"))
    assert isinstance(build_email_provider(), CaptureEmailProvider)
    monkeypatch.setattr(settings, "email_capture_dir", None)
    with pytest.raises(ValueError, match="email_capture_dir"):
        build_email_provider()


async def test_capture_provider_reports_write_failures(tmp_path: Path) -> None:
    from app.domains.email.providers.base import EmailMessage

    blocker = tmp_path / "file"
    blocker.write_text("x")
    captured = CaptureEmailProvider(str(blocker / "sub"), environment=Environment.development)
    result = await captured.send(
        EmailMessage(
            to_address="to@example.com",
            subject="s",
            html_body="h",
            from_address="noreply@example.com",
            from_name="Rudix",
        )
    )
    assert result.success is False
    assert result.error_detail == "capture write failed"


# ── metrics ──────────────────────────────────────────────────────────────────


def test_account_event_metric_has_fixed_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import metrics_auth

    monkeypatch.setattr(settings, "metrics_enabled", True)
    counter = metrics_auth.AUTH_ACCOUNT_EVENTS_TOTAL
    before = counter.labels(event="reset_completed", result="success")._value.get()
    metrics_auth.record_account_event("reset_completed", "success")
    assert counter.labels(event="reset_completed", result="success")._value.get() == before + 1
    assert metrics_auth.ACCOUNT_EVENTS == (
        "verification_requested",
        "verification_sent",
        "email_verified",
        "reset_requested",
        "reset_sent",
        "reset_completed",
        "token_rejected",
        "invitation_accepted",
    )
    monkeypatch.setattr(settings, "metrics_enabled", False)
    metrics_auth.record_account_event("reset_completed", "success")
    assert counter.labels(event="reset_completed", result="success")._value.get() == before + 1
