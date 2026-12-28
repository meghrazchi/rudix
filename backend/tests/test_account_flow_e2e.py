"""Invited user: accept, verify, sign in, reset, old session rejected (0.9.0, A1, R09-01).

Runs the whole account flow over HTTP against the application. The broker is replaced by a
function that runs the worker step in-process, and mail goes to a capturing provider, so the
links come from the messages the user would receive.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.auth.services import account_recovery_service as recovery
from app.domains.email.services.email_service import EmailOutcome
from app.interfaces.http import auth_account
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User
from tests.account_email_support import deliver, published  # noqa: F401 - fixture
from tests.account_recovery_support import (
    NEW_PASSWORD,
    PASSWORD,
    CapturingProvider,
    account_client,  # noqa: F401 - fixture
    email_service,
    login,
    provider,  # noqa: F401 - fixture
    refresh_cookie,
    seed_user,
)

API = "/api/v1"

# Session revocation and single-use consumption also run on PostgreSQL (make test-postgres).
pytestmark = pytest.mark.both_dialects


async def test_invited_user_accepts_verifies_signs_in_and_resets(
    account_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    provider: CapturingProvider,  # noqa: F811
    published: list[dict[str, Any]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Verification is enforced for accounts created from now on.
    monkeypatch.setattr(settings, "auth_email_verification_required", True)
    admin = await seed_user(db_session, verified=True)
    membership = (
        await db_session.execute(
            select(OrganizationMember).where(OrganizationMember.user_id == admin.id)
        )
    ).scalar_one()
    membership.role = OrganizationRole.owner.value
    await db_session.commit()
    monkeypatch.setattr(settings, "auth_email_verification_enforced_from", admin.created_at)

    async def run_worker(task_name: str, kwargs: dict[str, Any]) -> None:
        send = (
            recovery.send_password_reset
            if task_name == auth_account.SEND_PASSWORD_RESET_TASK
            else recovery.send_verification
        )
        await send(
            db_session,
            email=kwargs["email"],
            ip=kwargs["ip"],
            email_service=email_service(provider),
        )
        await db_session.commit()

    pending: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        auth_account, "enqueue_account_task", lambda name, kwargs: pending.append((name, kwargs))
    )

    admin_login = await login(account_client, admin.email, PASSWORD)
    assert admin_login.status_code == 200
    admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

    # 1. The admin invites a new person; the invitation email carries the accept link.
    invited_email = "new.person@example.com"
    invite = await account_client.post(
        f"{API}/team/members/invite",
        headers=admin_headers,
        json={"email": invited_email, "role": "member", "name": "New Person"},
    )
    assert invite.status_code == 201
    assert [call["kind"] for call in published] == ["invite"]
    assert await deliver(db_session, published[0], provider) is EmailOutcome.sent
    invite_token = provider.last_token()
    assert invite_token not in str(published)

    # 2. Accepting sets the password and proves the mailbox.
    accepted = await account_client.post(
        f"{API}/team/invitations/accept", json={"token": invite_token, "password": PASSWORD}
    )
    assert accepted.status_code == 200
    assert accepted.json()["password_set"] is True

    # 3. An account created by an admin without an invitation must verify first.
    organization = await db_session.get(Organization, admin.organization_id)
    unverified = await seed_user(
        db_session, email="second.person@example.com", organization=organization
    )
    blocked = await login(account_client, unverified.email, PASSWORD)
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "email_not_verified"
    resend = await account_client.post(
        f"{API}/auth/resend-verification", json={"email": unverified.email}
    )
    assert resend.status_code == 202
    for name, kwargs in pending:
        await run_worker(name, kwargs)
    pending.clear()
    verified = await account_client.post(
        f"{API}/auth/verify-email", json={"token": provider.last_token()}
    )
    assert verified.status_code == 200
    assert (await login(account_client, unverified.email, PASSWORD)).status_code == 200

    # 4. The invited user signs in.
    session = await login(account_client, invited_email, PASSWORD)
    assert session.status_code == 200
    old_access = session.json()["access_token"]
    old_refresh = refresh_cookie(session)

    # 5. Forgot password, then reset through the emailed link.
    forgot = await account_client.post(
        f"{API}/auth/forgot-password", json={"email": invited_email.upper()}
    )
    assert forgot.status_code == 202
    assert [name for name, _ in pending] == [auth_account.SEND_PASSWORD_RESET_TASK]
    for name, kwargs in pending:
        await run_worker(name, kwargs)
    reset_link = provider.messages[-1].html_body
    assert "/reset-password#token=" in reset_link
    reset = await account_client.post(
        f"{API}/auth/reset-password",
        json={"token": provider.last_token(), "new_password": NEW_PASSWORD},
    )
    assert reset.status_code == 200

    # 6. The old session is rejected everywhere; the new password works.
    assert (
        await account_client.post(
            f"{API}/auth/token/refresh", cookies={"rudix_refresh_token": old_refresh}
        )
    ).status_code == 401
    assert (
        await account_client.get(
            f"{API}/auth/session", headers={"Authorization": f"Bearer {old_access}"}
        )
    ).status_code == 401
    assert (await login(account_client, invited_email, PASSWORD)).status_code == 401
    assert (await login(account_client, invited_email, NEW_PASSWORD)).status_code == 200

    user = (await db_session.execute(select(User).where(User.email == invited_email))).scalar_one()
    assert user.email_verified_at is not None
    assert [call["kind"] for call in published] == [
        "invite",
        "account_welcome",
        "invitation_accepted",
        "password_changed",
    ]
