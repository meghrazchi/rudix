"""R17-03 review fixes: exemptions, WebSocket and SCIM gates, staleness, storage races."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat import ws_auth
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.core.settings.portability import PortabilitySettings
from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
from app.domains.auth.services import mfa_challenge, one_time_tokens
from app.domains.auth.services.mfa_service import MfaError
from app.domains.portability.services import archive_storage as st
from app.domains.portability.services import job_guard, retention
from app.domains.portability.services import org_lifecycle as lc
from app.interfaces.http import scim_common
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.portability import WorkspacePortabilityJob
from app.models.user import User
from tests.test_portability_storage_jobs import FakeClient

# ------------------------------------------------------------ finding 2 and 3: exemptions


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/admin/portability/exports",
        "/admin/portability",
        "/api/admin/portability/x",
        "/api/v1/auth/logout-all",
        "/api/v1/auth/mfa/step-up",
        "/api/v1/auth/password/change",
        "/api/v1/me/sign-out-all",
    ],
)
@pytest.mark.parametrize("state", ["read_only", "importing"])
def test_session_management_and_portability_stay_writable(state: str, path: str) -> None:
    assert lc.write_block_for(state, "POST", path) is None


@pytest.mark.parametrize(
    "path",
    [
        "/x/admin/portability/exports",
        "/api/v1/x/auth/logout",
        "/api/v1/admin/portability-evil",
        "/api/v1/authors",
        "/api/v1/chat/query",
        "/api/v1/search",
    ],
)
def test_lookalike_paths_are_not_exempt(path: str) -> None:
    assert lc.write_block_for("read_only", "POST", path) is not None


def test_read_only_message_mentions_chat_and_search() -> None:
    blocked = lc.write_block_for("read_only", "POST", "/api/v1/chat/query")
    assert blocked is not None and blocked.status_code == 403
    assert "chat" in blocked.message and "search" in blocked.message


# ------------------------------------------------------------------- finding 1: WebSocket


async def _org(session: AsyncSession, state: str) -> Organization:
    organization = Organization(name="Gate", slug=f"gate-{uuid4().hex[:8]}", lifecycle_state=state)
    session.add(organization)
    await session.commit()
    return organization


def _principal(organization_id: object) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(uuid4()),
        organization_id=None if organization_id is None else str(organization_id),
        email="a@example.com",
        roles=["member"],
        auth_provider="app",
    )


@pytest.mark.asyncio
async def test_lifecycle_gate_follows_state(db_session: AsyncSession) -> None:
    active = _principal((await _org(db_session, "active")).id)
    assert await ws_auth._lifecycle_gate(db_session, active, None) == (active, None)
    for state in ("read_only", "importing", "import_failed"):
        principal = _principal((await _org(db_session, state)).id)
        assert await ws_auth._lifecycle_gate(db_session, principal, None) == (
            None,
            "organization_unavailable",
        )
    # Already failed, no organization, malformed id, unknown organization.
    assert await ws_auth._lifecycle_gate(db_session, None, "x") == (None, "x")
    no_org = _principal(None)
    assert await ws_auth._lifecycle_gate(db_session, no_org, None) == (no_org, None)
    bad = _principal("not-a-uuid")
    assert await ws_auth._lifecycle_gate(db_session, bad, None) == (bad, None)
    assert (await ws_auth._lifecycle_gate(db_session, _principal(uuid4()), None))[0] is None


@pytest.mark.asyncio
async def test_handshake_refuses_read_only_organizations(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from starlette.datastructures import Headers

    org = await _org(db_session, "read_only")
    principal = _principal(org.id)

    async def fake_auth(request: Any, session: Any) -> tuple[Any, None]:
        return principal, None

    monkeypatch.setattr(ws_auth, "_authenticate_request", fake_auth)
    result = await ws_auth.authenticate_ws_handshake(
        headers=Headers({"authorization": "Bearer x"}),
        client=None,
        ticket=None,
        token=None,
        db_session=db_session,
    )
    assert result.principal is None and result.failure == "organization_unavailable"

    async def fake_ticket(session: Any, claims: Any) -> tuple[Any, None]:
        return principal, None

    async def redeem(ticket: str) -> object:
        return object()

    monkeypatch.setattr(ws_auth, "_ticket_principal", fake_ticket)
    monkeypatch.setattr(ws_auth.ws_ticket_service, "redeem", redeem)
    result = await ws_auth.authenticate_ws_handshake(
        headers=Headers({}), client=None, ticket="t", token=None, db_session=db_session
    )
    assert result.failure == "organization_unavailable"


# ------------------------------------------------------------------------ SCIM


class _Stub:
    def __init__(self, organization_id: object) -> None:
        self.config = SimpleNamespace(organization_id=organization_id)

    def authenticate_scim_request(self, header: str | None) -> str:
        return "hash"

    async def get_config_by_token_hash(self, session: Any, *, token_hash: str) -> Any:
        return self.config


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "method", "expected"),
    [
        ("read_only", "POST", 403),
        ("importing", "DELETE", 409),
        ("import_failed", "PATCH", 409),
        ("read_only", "GET", None),
        ("active", "PUT", None),
    ],
)
async def test_scim_writes_follow_the_lifecycle(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    state: str,
    method: str,
    expected: int | None,
) -> None:
    org = await _org(db_session, state)
    monkeypatch.setattr(scim_common, "_scim_service", _Stub(org.id))

    async def no_bind(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(scim_common, "bind_resolved_tenant", no_bind)
    if expected is None:
        assert await scim_common.authenticate_scim("Bearer x", db_session, method=method)
        return
    with pytest.raises(scim_common.ScimError) as caught:
        await scim_common.authenticate_scim("Bearer x", db_session, method=method)
    assert caught.value.status_code == expected


@pytest.mark.asyncio
async def test_scim_write_for_unknown_state_row_is_allowed(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scim_common, "_scim_service", _Stub(uuid4()))

    async def no_bind(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(scim_common, "bind_resolved_tenant", no_bind)
    assert await scim_common.authenticate_scim("Bearer x", db_session, method="POST")
    assert status.HTTP_409_CONFLICT == 409


# --------------------------------------------------------------------- finding 4


async def _job(
    session: AsyncSession,
    org: Organization,
    *,
    status: str = "running",
    updated: datetime | None = None,
    expires: datetime | None = None,
) -> WorkspacePortabilityJob:
    job = WorkspacePortabilityJob(
        organization_id=org.id,
        job_type="export",
        status=status,
        kind="full",
        expires_at=expires,
    )
    session.add(job)
    await session.flush()
    if updated is not None:
        job.updated_at = updated
    await session.commit()
    return job


@pytest.mark.asyncio
async def test_stale_running_jobs_do_not_count_toward_the_global_cap(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "portability_max_concurrent_jobs", 1)
    monkeypatch.setattr(settings, "portability_job_stale_seconds", 300)
    org = await _org(db_session, "active")
    await _job(db_session, org)
    assert await job_guard.count_running_jobs(db_session) == 1
    assert not await job_guard.may_start(db_session)
    later = datetime.now(UTC) + timedelta(seconds=301)
    assert await job_guard.count_running_jobs(db_session, now=later) == 0
    assert await job_guard.may_start(db_session, now=later)


# --------------------------------------------------------------------- finding 6


@pytest.mark.asyncio
async def test_mfa_challenge_ignores_unselectable_organizations(db_session: AsyncSession) -> None:
    org = await _org(db_session, "importing")
    user = User(
        organization_id=org.id,
        external_auth_id=f"mfa-{uuid4().hex[:8]}",
        email=f"mfa-{uuid4().hex[:8]}@example.com",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(OrganizationMember(organization_id=org.id, user_id=user.id, role="member"))
    await db_session.commit()
    raw = await one_time_tokens.issue(
        db_session,
        purpose=OneTimeTokenPurpose.mfa_challenge,
        user_id=user.id,
        organization_id=org.id,
        ttl_seconds=300,
    )
    with pytest.raises(MfaError) as caught:
        await mfa_challenge.load_challenge(
            db_session, raw_token=raw, purpose=OneTimeTokenPurpose.mfa_challenge
        )
    assert caught.value.code == "invalid_or_expired_token"


# --------------------------------------------------------------------- finding 7


@pytest.mark.parametrize("value", [".", "..", "a/../b", "a//b", "/x"])
def test_archive_prefix_rejects_dot_segments(value: str) -> None:
    with pytest.raises(ValidationError):
        PortabilitySettings(portability_archive_prefix=value)


def test_archive_prefix_accepts_normal_values() -> None:
    assert PortabilitySettings(portability_archive_prefix="a.b-c_d").portability_archive_prefix == (
        "a.b-c_d"
    )


@pytest.mark.asyncio
async def test_get_after_head_missing_maps_to_not_found() -> None:
    client = FakeClient({"k": b"abc"})

    def gone(**_: Any) -> dict[str, Any]:
        error = Exception("gone")
        error.response = {"Error": {"Code": "NoSuchKey"}}  # type: ignore[attr-defined]
        raise error

    client.get_object = gone  # type: ignore[method-assign]
    with pytest.raises(st.ArchiveNotFound):
        await st.open_download(client, "k", None)

    def boom(**_: Any) -> dict[str, Any]:
        raise RuntimeError("boom")

    client.get_object = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        await st.open_download(client, "k", None)


@pytest.mark.asyncio
async def test_retention_purges_failed_jobs_without_expiry(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await _org(db_session, "active")
    old = datetime.now(UTC) - timedelta(days=settings.portability_archive_expiry_days + 1)
    stale = await _job(db_session, org, status="failed", updated=old)
    fresh = await _job(db_session, org, status="failed")
    running = await _job(db_session, org, status="running", updated=old)
    client = FakeClient({st.upload_object_key(org.id, stale.id): b"x"})
    result = await retention.purge_expired(db_session, client)
    await db_session.commit()
    await db_session.refresh(stale)
    await db_session.refresh(fresh)
    await db_session.refresh(running)
    assert result["expired"] == 1 and result["objects_deleted"] == 1
    assert (stale.status, fresh.status, running.status) == ("expired", "failed", "running")
