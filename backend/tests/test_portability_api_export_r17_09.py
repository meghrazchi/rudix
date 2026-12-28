"""R17-09: full export API (access, flag, re-authentication, rate limit, download, cancel)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from mfa_support import (
    API,
    PASSWORD,
    bearer,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
    seed_api_key,
    seed_member,
    seed_org,
    seed_session_row,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.recent_auth import REAUTH_HEADER
from app.clients import redis_client as redis_module
from app.core.config import RateLimitRedisFailureMode, settings
from app.domains.portability.services import archive_storage
from app.interfaces.http import admin_portability, admin_portability_full
from app.models.enums import OrganizationRole
from app.models.portability import WorkspacePortabilityJob
from app.models.usage import AuditLog
from app.rate_limit import sliding_window

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]

BASE = f"{API}/admin/portability"
PASS = "correct horse battery staple"


class Owner:
    def __init__(self, access: str, org_id: UUID, user_id: UUID) -> None:
        self.access = access
        self.org_id = org_id
        self.user_id = user_id


async def member(
    db: AsyncSession, role: OrganizationRole = OrganizationRole.owner, org: Any = None
) -> Owner:
    organization = org or await seed_org(db)
    user = await seed_member(db, organization=organization, role=role)
    access, _ = await seed_session_row(db, user, organization.id)
    return Owner(access, organization.id, user.id)


async def reauth(client: AsyncClient, owner: Owner) -> dict[str, str]:
    response = await client.post(
        f"{API}/auth/reauthenticate", headers=bearer(owner.access), json={"password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return bearer(owner.access, **{REAUTH_HEADER: response.json()["reauth_token"]})


@pytest.fixture(autouse=True)
def enabled(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    monkeypatch.setattr(settings, "feature_enable_organization_full_export", True)
    monkeypatch.setattr(settings, "auth_step_up_mode", "mfa_enrolled")
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(admin_portability, "enqueue_export", lambda **kw: sent.append(kw))
    return sent


def body(**extra: Any) -> dict[str, Any]:
    return {"kind": "full", "passphrase": PASS, **extra}


async def create(
    client: AsyncClient, owner: Owner, headers: dict[str, str] | None = None, **extra: Any
) -> Any:
    return await client.post(
        f"{BASE}/exports", headers=headers or await reauth(client, owner), json=body(**extra)
    )


def code(response: Any) -> str:
    return str(response.json()["detail"]["code"])


async def test_owner_creates_a_full_export(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    enabled: list[dict[str, Any]],
) -> None:
    owner = await member(db_session)
    response = await create(
        mfa_client, owner, options={"strict": True, "include_graph": False, "date_scopes": ["chat"]}
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["kind"] == "full" and data["status"] == "queued"
    assert data["download_available"] is False
    assert enabled[0]["passphrase"] == PASS and str(enabled[0]["job_id"]) == data["job_id"]
    assert PASS not in response.text
    job = await db_session.get(WorkspacePortabilityJob, UUID(data["job_id"]))
    assert job is not None and job.parameters_json["strict"] is True
    rows = (
        (
            await db_session.execute(
                select(AuditLog).where(AuditLog.action == "organization_data.export.requested")
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1 and PASS not in str(rows[0].metadata_json)
    assert rows[0].metadata_json["surface"] == "api"


@pytest.mark.parametrize("role", [OrganizationRole.admin, OrganizationRole.member])
async def test_non_owners_are_refused_without_using_the_token(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    role: OrganizationRole,
) -> None:
    caller = await member(db_session, role)
    headers = await reauth(mfa_client, caller)
    refused = await create(mfa_client, caller, headers)
    assert refused.status_code == 403
    again = await mfa_client.post(
        f"{API}/auth/reauthenticate", headers=bearer(caller.access), json={"password": PASSWORD}
    )
    assert again.status_code == 200


async def test_api_key_is_refused(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    user = await seed_member(db_session, organization=await seed_org(db_session))
    key = await seed_api_key(db_session, owner.org_id, user, ["documents:view"])
    response = await mfa_client.post(
        f"{BASE}/exports", headers={"Authorization": f"Bearer {key}"}, json=body()
    )
    assert response.status_code in (401, 403)


async def test_flag_off_refuses_before_reauth(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    monkeypatch.setattr(settings, "feature_enable_organization_full_export", False)
    response = await create(mfa_client, owner)
    assert response.status_code == 403 and code(response) == "feature_disabled"


async def test_reauthentication_is_required(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    response = await create(mfa_client, owner, bearer(owner.access))
    assert response.status_code == 403 and code(response) == "reauth_required"
    assert (await db_session.execute(select(WorkspacePortabilityJob))).first() is None


@pytest.mark.parametrize("passphrase", [None, "short"])
async def test_passphrase_must_be_long_enough(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    passphrase: str | None,
) -> None:
    owner = await member(db_session)
    payload: dict[str, Any] = {"kind": "full"}
    if passphrase:
        payload["passphrase"] = passphrase
    response = await mfa_client.post(
        f"{BASE}/exports", headers=await reauth(mfa_client, owner), json=payload
    )
    assert response.status_code == 422 and code(response) == "passphrase_invalid"
    assert "short" not in response.text.replace("passphrase_invalid", "")


async def test_date_range_must_be_ordered(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    response = await create(
        mfa_client,
        owner,
        options={"date_from": "2026-02-01T00:00:00Z", "date_to": "2026-01-01T00:00:00Z"},
    )
    assert response.status_code == 422 and code(response) == "date_range_invalid"


async def test_second_job_is_a_conflict(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    first = await create(mfa_client, owner)
    second = await create(mfa_client, owner)
    assert second.status_code == 409 and code(second) == "job_already_running"
    assert second.json()["detail"]["job_id"] == first.json()["job_id"]


async def test_queue_failure_ends_the_job(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    def broken(**_: Any) -> None:
        raise ConnectionError("broker down")

    monkeypatch.setattr(admin_portability, "enqueue_export", broken)
    owner = await member(db_session)
    response = await create(mfa_client, owner)
    assert response.status_code == 503 and code(response) == "queue_unavailable"
    job = (await db_session.execute(select(WorkspacePortabilityJob))).scalar_one()
    assert job.status == "failed"
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert "organization_data.job.failed" in actions


async def test_rate_limit_runs_before_reauth(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    headers = await reauth(mfa_client, owner)

    class Verdict:
        allowed = False
        retry_after_seconds = 5

    async def deny(redis: Any, **kwargs: Any) -> Verdict:
        verdict = Verdict()
        verdict.allowed = not str(kwargs["user_key"]).endswith("portability.export:org")
        return verdict

    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_disable_in_test", False)
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", RateLimitRedisFailureMode.open)
    monkeypatch.setattr(redis_module, "redis_client", object())
    monkeypatch.setattr(sliding_window, "check", deny)
    limited = await create(mfa_client, owner, headers)
    assert limited.status_code == 429
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    ok = await create(mfa_client, owner, headers)
    assert ok.status_code == 201, ok.text


async def test_f186_export_shape_is_unchanged(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    admin = await member(db_session, OrganizationRole.admin)
    response = await mfa_client.post(
        f"{BASE}/exports", headers=bearer(admin.access), json={"sections": ["collections"]}
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["kind"] == "metadata_v1" and data["job_type"] == "export"
    assert data["parameters"] is not None and "download_available" in data
    listing = await mfa_client.get(f"{BASE}/jobs", headers=bearer(admin.access))
    assert listing.json()["total"] == 1


# ---- download and cancel ---------------------------------------------------------------


async def completed_export(
    db: AsyncSession, owner: Owner, **changes: Any
) -> WorkspacePortabilityJob:
    values: dict[str, Any] = {
        "organization_id": owner.org_id,
        "created_by_user_id": owner.user_id,
        "job_type": "export",
        "kind": "full",
        "status": "completed",
        "stage": "completed",
        "archive_object_key": "portability/x/y/archive.rxa",
        "archive_sha256": "ab" * 32,
        "expires_at": datetime.now(UTC) + timedelta(days=1),
        "progress_json": {"checkpoint": {"secret": 1}, "stage": "done"},
    }
    values.update(changes)
    job = WorkspacePortabilityJob(**values)
    db.add(job)
    await db.commit()
    return job


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"calls": [], "error": None}

    async def chunks() -> AsyncIterator[bytes]:
        yield b"abc"
        yield b"def"

    async def fake_open(client: Any, key: str, range_header: str | None) -> Any:
        state["calls"].append((key, range_header))
        if state["error"] is not None:
            raise state["error"]
        partial = range_header is not None
        return archive_storage.ArchiveDownload(
            status_code=206 if partial else 200,
            headers={"Content-Length": "6", "Accept-Ranges": "bytes"},
            chunks=chunks(),
        )

    monkeypatch.setattr(archive_storage, "open_download", fake_open)
    monkeypatch.setattr(admin_portability_full, "get_object_storage_client", lambda: object())
    return state


async def test_download_streams_with_range_and_audits(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    storage: dict[str, Any],
) -> None:
    owner = await member(db_session)
    job = await completed_export(db_session, owner)
    url = f"{BASE}/exports/{job.id}/download"
    whole = await mfa_client.get(url, headers=bearer(owner.access))
    assert whole.status_code == 200 and whole.content == b"abcdef"
    part = await mfa_client.get(url, headers={**bearer(owner.access), "Range": "bytes=0-2"})
    assert part.status_code == 206
    assert storage["calls"][1] == ("portability/x/y/archive.rxa", "bytes=0-2")
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert actions.count("organization_data.export.downloaded") == 2


@pytest.mark.parametrize(
    ("error", "status_code", "name"),
    [
        (archive_storage.RangeNotSatisfiable(6), 416, "range_not_satisfiable"),
        (archive_storage.ArchiveNotFound(), 404, "not_found"),
    ],
)
async def test_download_errors(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    storage: dict[str, Any],
    error: Exception,
    status_code: int,
    name: str,
) -> None:
    owner = await member(db_session)
    job = await completed_export(db_session, owner)
    storage["error"] = error
    response = await mfa_client.get(
        f"{BASE}/exports/{job.id}/download", headers=bearer(owner.access)
    )
    assert response.status_code == status_code and code(response) == name
    if status_code == 416:
        assert response.headers["Content-Range"] == "bytes */6"


async def test_download_refusals(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    storage: dict[str, Any],
) -> None:
    owner = await member(db_session)
    other = await member(db_session)
    running = await completed_export(db_session, owner, status="running", archive_object_key=None)
    expired = await completed_export(
        db_session, owner, expires_at=datetime.now(UTC) - timedelta(days=1)
    )
    foreign = await completed_export(db_session, other)
    admin = await member(db_session, OrganizationRole.admin, org=await seed_org(db_session))
    ok = await completed_export(db_session, owner)
    headers = bearer(owner.access)
    assert (
        await mfa_client.get(f"{BASE}/exports/{running.id}/download", headers=headers)
    ).status_code == 409
    gone = await mfa_client.get(f"{BASE}/exports/{expired.id}/download", headers=headers)
    assert gone.status_code == 410
    cross = await mfa_client.get(f"{BASE}/exports/{foreign.id}/download", headers=headers)
    assert cross.status_code == 404
    denied = await mfa_client.get(
        f"{BASE}/exports/{uuid4()}/download", headers=bearer(admin.access)
    )
    assert denied.status_code == 403
    monkeypatch.setattr(admin_portability_full, "get_object_storage_client", lambda: None)
    down = await mfa_client.get(f"{BASE}/exports/{ok.id}/download", headers=headers)
    assert down.status_code == 503 and code(down) == "storage_unavailable"


async def test_job_view_adds_full_fields_and_hides_checkpoint(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    job = await completed_export(db_session, owner)
    response = await mfa_client.get(f"{BASE}/jobs/{job.id}", headers=bearer(owner.access))
    data = response.json()
    assert data["kind"] == "full" and data["download_available"] is True
    assert data["archive_sha256"] == "ab" * 32 and data["progress"] == {"stage": "done"}
    naive = await completed_export(db_session, owner, expires_at=datetime.now() + timedelta(days=1))
    again = await mfa_client.get(f"{BASE}/jobs/{naive.id}", headers=bearer(owner.access))
    assert again.json()["download_available"] is True


async def test_cancel_sets_flag_once_and_isolates_orgs(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    other = await member(db_session)
    running = await completed_export(db_session, owner, status="running")
    done = await completed_export(db_session, owner)
    admin = await member(db_session, OrganizationRole.admin, org=await seed_org(db_session))
    own = await completed_export(db_session, admin, status="running")
    imp = await completed_export(db_session, owner, job_type="import", status="running")
    url = f"{BASE}/jobs/{running.id}/cancel"
    first = await mfa_client.post(url, headers=bearer(owner.access))
    assert first.status_code == 202 and first.json()["job"]["cancel_requested_at"]
    stamp = first.json()["job"]["cancel_requested_at"]
    second = await mfa_client.post(url, headers=bearer(owner.access))
    assert second.json()["job"]["cancel_requested_at"] == stamp
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert actions.count("organization_data.job.cancel_requested") == 1
    finished = await mfa_client.post(f"{BASE}/jobs/{done.id}/cancel", headers=bearer(owner.access))
    assert finished.status_code == 409 and code(finished) == "job_not_cancellable"
    cross = await mfa_client.post(url, headers=bearer(other.access))
    assert cross.status_code == 404
    refused = await mfa_client.post(f"{BASE}/jobs/{own.id}/cancel", headers=bearer(admin.access))
    assert refused.status_code == 403
    hidden = await mfa_client.post(f"{BASE}/jobs/{imp.id}/cancel", headers=bearer(owner.access))
    assert hidden.status_code == 404
    monkeypatch.setattr(settings, "org_import_api_enabled", True)
    shown = await mfa_client.post(f"{BASE}/jobs/{imp.id}/cancel", headers=bearer(owner.access))
    assert shown.status_code == 202
