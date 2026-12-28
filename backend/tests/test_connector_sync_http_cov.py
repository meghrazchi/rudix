"""Adapter-level coverage for app.interfaces.http.connector_sync.

The sync engine itself is covered elsewhere; here it is replaced by a fake so the tests pin
down the HTTP contract: response mapping, error-to-status mapping, ownership checks, review
gating, task dispatch and the platform kill switch.
"""

import os
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, ClassVar
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from app.auth.factory import get_auth_provider
from app.auth.token_codec import create_app_access_token
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.domains.connectors.repositories import connectors as connectors_repo_module
from app.domains.connectors.services.connector_service import ConnectorPlatformDisabledError
from app.domains.connectors.services.sync_engine import SyncEngineError
from app.interfaces.http import connector_sync as sync_http
from app.main import app
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def _job(connection_id: UUID, org_id: UUID, **kw: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": uuid4(),
        "organization_id": org_id,
        "connection_id": connection_id,
        "external_source_id": None,
        "collection_id": None,
        "name": "Nightly",
        "status": "active",
        "schedule_json": {"type": "interval", "interval_minutes": 60},
        "last_run_at": None,
        "error_message": None,
        "created_at": NOW,
        "updated_at": NOW,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _run(connection_id: UUID, org_id: UUID, **kw: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": uuid4(),
        "organization_id": org_id,
        "sync_job_id": uuid4(),
        "connection_id": connection_id,
        "external_source_id": None,
        "status": "queued",
        "trigger_type": "manual",
        "sync_version": 3,
        "started_at": None,
        "completed_at": None,
        "items_seen": 0,
        "items_upserted": 0,
        "items_deleted": 0,
        "cursor_before_json": None,
        "cursor_after_json": None,
        "error_message": None,
        "error_details_json": None,
        "created_at": NOW,
        "updated_at": NOW,
        "checkpoint_at": None,
        "pages_committed": None,
        "last_progress_at": None,
        "waiting_reason": None,
        "resume_at": None,
        "retry_count": 0,
        "items_skipped": 0,
        "deletions_held": 0,
        "lease_owner": None,
        "heartbeat_at": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


class FakeEngine:
    """Records calls and returns/raises whatever the test configures."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.results: dict[str, Any] = {}

    def _do(self, name: str, kwargs: dict[str, Any]) -> Any:
        self.calls.append((name, kwargs))
        result = self.results.get(name)
        if isinstance(result, Exception):
            raise result
        return result

    async def create_sync_job(self, session: Any, **kw: Any) -> Any:
        return self._do("create_sync_job", kw)

    async def list_sync_jobs(self, session: Any, **kw: Any) -> Any:
        return self._do("list_sync_jobs", kw)

    async def get_sync_job(self, session: Any, **kw: Any) -> Any:
        return self._do("get_sync_job", kw)

    async def update_sync_job_status(self, session: Any, **kw: Any) -> Any:
        return self._do("update_sync_job_status", kw)

    async def trigger_manual_sync(self, session: Any, **kw: Any) -> Any:
        return self._do("trigger_manual_sync", kw)

    async def retry_failed_sync(self, session: Any, **kw: Any) -> Any:
        return self._do("retry_failed_sync", kw)

    async def trigger_full_resync(self, session: Any, **kw: Any) -> Any:
        return self._do("trigger_full_resync", kw)

    async def cancel_run(self, session: Any, **kw: Any) -> Any:
        return self._do("cancel_run", kw)

    async def list_sync_runs(self, session: Any, **kw: Any) -> Any:
        return self._do("list_sync_runs", kw)

    async def get_sync_run(self, session: Any, **kw: Any) -> Any:
        return self._do("get_sync_run", kw)


class FakeReview:
    confirmed = True

    async def is_confirmed(self, *args: Any, **kwargs: Any) -> bool:
        return FakeReview.confirmed


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> FakeEngine:
    fake = FakeEngine()
    monkeypatch.setattr(sync_http, "_engine", lambda: fake)
    return fake


@pytest.fixture
def sent_tasks(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    sent: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        sync_http.celery_app, "send_task", lambda name, kwargs: sent.append((name, kwargs))
    )
    return sent


@pytest_asyncio.fixture
async def client(monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession) -> AsyncClient:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    monkeypatch.setattr(sync_http, "ensure_connector_platform_enabled", lambda: None)
    FakeReview.confirmed = True
    monkeypatch.setattr(sync_http, "PermissionReviewService", FakeReview)
    get_auth_provider.cache_clear()

    async def _override() -> AsyncSession:
        yield db_session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    app.dependency_overrides.clear()


async def _principal(
    db: AsyncSession, role: OrganizationRole = OrganizationRole.admin
) -> tuple[User, Organization]:
    org = Organization(name="Sync Cov", slug=f"sc-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"sc-{uuid4().hex[:8]}",
        email=f"sc-{uuid4().hex[:8]}@example.com",
    )
    db.add(user)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role.value))
    await db.commit()
    return user, org


def _h(user: User, org: Organization) -> dict[str, str]:
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return {"Authorization": f"Bearer {token}", "X-Organization-ID": str(org.id)}


BASE = "/api/v1/connectors"


# --- helpers ---------------------------------------------------------------


def test_platform_guard_maps_disabled_to_503(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise() -> None:
        raise ConnectorPlatformDisabledError("connectors are off")

    monkeypatch.setattr(sync_http, "ensure_connector_platform_enabled", _raise)
    with pytest.raises(sync_http.HTTPException) as exc:
        sync_http._require_connector_platform_enabled()
    assert exc.value.status_code == 503
    assert exc.value.detail == "connectors are off"


def test_response_mappers_fill_defaults_for_missing_json_fields() -> None:
    conn, org = uuid4(), uuid4()
    run = sync_http._run_response(
        _run(conn, org, started_at=NOW, checkpoint_at=NOW, cursor_after_json={"page": 2})
    )
    assert run.cursor_before == {}
    assert run.cursor_after == {"page": 2}
    assert run.error_details == {}
    assert run.pages_committed == 0
    assert run.started_at == NOW.isoformat()
    assert run.checkpoint_at == NOW.isoformat()
    job = sync_http._job_response(_job(conn, org, schedule_json=None, last_run_at=NOW))
    assert job.schedule == {}
    assert job.last_run_at == NOW.isoformat()


# --- sync jobs --------------------------------------------------------------


@pytest.mark.asyncio
async def test_sync_job_crud_maps_engine_results_and_errors(
    client: AsyncClient, db_session: AsyncSession, engine: FakeEngine
) -> None:
    admin, org = await _principal(db_session)
    conn = uuid4()
    job = _job(conn, org.id, collection_id=uuid4())
    engine.results["create_sync_job"] = job
    engine.results["list_sync_jobs"] = [job]
    engine.results["get_sync_job"] = job

    created = await client.post(
        f"{BASE}/{conn}/sync-jobs",
        json={"name": "Nightly", "collection_id": str(job.collection_id)},
        headers=_h(admin, org),
    )
    assert created.status_code == 201, created.text
    assert created.json()["id"] == str(job.id)
    assert created.json()["collection_id"] == str(job.collection_id)
    kwargs = engine.calls[0][1]
    assert kwargs["organization_id"] == org.id
    assert kwargs["user_id"] == admin.id
    assert kwargs["collection_id"] == job.collection_id
    assert kwargs["schedule"] == {"type": "interval", "interval_minutes": 60}

    listed = await client.get(f"{BASE}/{conn}/sync-jobs", headers=_h(admin, org))
    assert listed.json()["total"] == 1
    fetched = await client.get(f"{BASE}/{conn}/sync-jobs/{job.id}", headers=_h(admin, org))
    assert fetched.status_code == 200
    other_conn = await client.get(f"{BASE}/{uuid4()}/sync-jobs/{job.id}", headers=_h(admin, org))
    assert other_conn.status_code == 404
    assert other_conn.json()["detail"] == "sync job not found"

    engine.results["get_sync_job"] = None
    assert (
        await client.get(f"{BASE}/{conn}/sync-jobs/{uuid4()}", headers=_h(admin, org))
    ).status_code == 404

    engine.results["create_sync_job"] = SyncEngineError("connection not found")
    failed = await client.post(
        f"{BASE}/{conn}/sync-jobs", json={"name": "x"}, headers=_h(admin, org)
    )
    assert failed.status_code == 404
    assert failed.json()["detail"] == "connection not found"


@pytest.mark.asyncio
async def test_update_sync_job_status_checks_ownership_and_input(
    client: AsyncClient, db_session: AsyncSession, engine: FakeEngine
) -> None:
    admin, org = await _principal(db_session)
    conn = uuid4()
    job = _job(conn, org.id, status="paused")
    engine.results["update_sync_job_status"] = job
    url = f"{BASE}/{conn}/sync-jobs/{job.id}"

    ok = await client.patch(url, json={"status": "paused"}, headers=_h(admin, org))
    assert ok.status_code == 200
    assert ok.json()["status"] == "paused"
    assert engine.calls[-1][1]["status"].value == "paused"

    invalid = await client.patch(url, json={"status": "exploded"}, headers=_h(admin, org))
    assert invalid.status_code == 422

    wrong_connection = await client.patch(
        f"{BASE}/{uuid4()}/sync-jobs/{job.id}", json={"status": "active"}, headers=_h(admin, org)
    )
    assert wrong_connection.status_code == 404

    engine.results["update_sync_job_status"] = SyncEngineError("job not found")
    missing = await client.patch(url, json={"status": "active"}, headers=_h(admin, org))
    assert missing.status_code == 404
    assert missing.json()["detail"] == "job not found"


# --- manual triggers --------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "method_name", "message"),
    [
        ("sync/now", "trigger_manual_sync", "Sync queued"),
        ("sync/full", "trigger_full_resync", "Full resync queued — cursor cleared"),
    ],
)
async def test_trigger_sync_dispatches_celery_task_and_scopes_to_org(
    client: AsyncClient,
    db_session: AsyncSession,
    engine: FakeEngine,
    sent_tasks: list[tuple[str, dict[str, Any]]],
    path: str,
    method_name: str,
    message: str,
) -> None:
    admin, org = await _principal(db_session)
    conn = uuid4()
    run = _run(conn, org.id)
    engine.results[method_name] = run
    job_id = uuid4()

    response = await client.post(f"{BASE}/{conn}/{path}?job_id={job_id}", headers=_h(admin, org))
    assert response.status_code == 200, response.text
    assert response.json() == {"sync_run_id": str(run.id), "status": "queued", "message": message}
    assert engine.calls[-1][1]["job_id"] == job_id
    assert engine.calls[-1][1]["organization_id"] == org.id
    assert sent_tasks == [
        (
            "connectors.sync.run",
            {"sync_run_id": str(run.id), "organization_id": str(org.id)},
        )
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "method_name"),
    [("sync/now", "trigger_manual_sync"), ("sync/full", "trigger_full_resync")],
)
async def test_trigger_sync_requires_permission_review_and_maps_conflicts(
    client: AsyncClient,
    db_session: AsyncSession,
    engine: FakeEngine,
    sent_tasks: list[tuple[str, dict[str, Any]]],
    path: str,
    method_name: str,
) -> None:
    admin, org = await _principal(db_session)
    conn = uuid4()

    FakeReview.confirmed = False
    blocked = await client.post(f"{BASE}/{conn}/{path}", headers=_h(admin, org))
    assert blocked.status_code == 409
    assert "review" in blocked.json()["detail"].lower()
    assert engine.calls == []

    FakeReview.confirmed = True
    engine.results[method_name] = SyncEngineError("a sync is already running")
    conflict = await client.post(f"{BASE}/{conn}/{path}", headers=_h(admin, org))
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "a sync is already running"
    assert sent_tasks == []


@pytest.mark.asyncio
async def test_sync_endpoints_respect_roles_and_platform_kill_switch(
    client: AsyncClient,
    db_session: AsyncSession,
    engine: FakeEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    member, member_org = await _principal(db_session, OrganizationRole.member)
    admin, org = await _principal(db_session)
    conn = uuid4()

    forbidden = await client.post(f"{BASE}/{conn}/sync/now", headers=_h(member, member_org))
    assert forbidden.status_code == 403
    assert engine.calls == []

    def _off() -> None:
        raise ConnectorPlatformDisabledError("Connector platform is disabled")

    monkeypatch.setattr(sync_http, "ensure_connector_platform_enabled", _off)
    disabled = await client.post(f"{BASE}/{conn}/sync/now", headers=_h(admin, org))
    assert disabled.status_code == 503
    assert disabled.json()["detail"] == "Connector platform is disabled"


@pytest.mark.asyncio
async def test_retry_and_cancel_sync_run(
    client: AsyncClient,
    db_session: AsyncSession,
    engine: FakeEngine,
    sent_tasks: list[tuple[str, dict[str, Any]]],
) -> None:
    admin, org = await _principal(db_session)
    conn = uuid4()
    run = _run(conn, org.id, status="failed")
    engine.results["retry_failed_sync"] = run
    engine.results["cancel_run"] = _run(conn, org.id, status="cancelled")

    retried = await client.post(f"{BASE}/sync-runs/{run.id}/retry", headers=_h(admin, org))
    assert retried.status_code == 200, retried.text
    assert retried.json()["message"] == "Sync retried"
    assert sent_tasks[0][1]["sync_run_id"] == str(run.id)

    engine.results["retry_failed_sync"] = SyncEngineError("run is not failed")
    not_failed = await client.post(f"{BASE}/sync-runs/{run.id}/retry", headers=_h(admin, org))
    assert not_failed.status_code == 409
    assert len(sent_tasks) == 1

    cancelled = await client.post(f"{BASE}/sync-runs/{run.id}/cancel", headers=_h(admin, org))
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    engine.results["cancel_run"] = SyncEngineError("run already finished")
    finished = await client.post(f"{BASE}/sync-runs/{run.id}/cancel", headers=_h(admin, org))
    assert finished.status_code == 409
    assert finished.json()["detail"] == "run already finished"


@pytest.mark.asyncio
async def test_list_and_get_sync_runs(
    client: AsyncClient, db_session: AsyncSession, engine: FakeEngine
) -> None:
    admin, org = await _principal(db_session)
    conn = uuid4()
    run = _run(conn, org.id, status="completed", items_seen=7, pages_committed=2)
    engine.results["list_sync_runs"] = [run, _run(conn, org.id)]
    engine.results["get_sync_run"] = run

    listed = await client.get(f"{BASE}/{conn}/sync-runs?limit=2", headers=_h(admin, org))
    assert listed.status_code == 200
    assert listed.json()["total"] == 2
    assert engine.calls[-1][1]["limit"] == 2
    assert listed.json()["items"][0]["items_seen"] == 7
    assert (
        await client.get(f"{BASE}/{conn}/sync-runs?limit=101", headers=_h(admin, org))
    ).status_code == 422

    got = await client.get(f"{BASE}/sync-runs/{run.id}", headers=_h(admin, org))
    assert got.status_code == 200
    assert got.json()["pages_committed"] == 2
    engine.results["get_sync_run"] = None
    missing = await client.get(f"{BASE}/sync-runs/{uuid4()}", headers=_h(admin, org))
    assert missing.status_code == 404
    assert missing.json()["detail"] == "sync run not found"


# --- conflicts --------------------------------------------------------------


def _conflict(conn: UUID, org_id: UUID, **kw: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": uuid4(),
        "organization_id": org_id,
        "connection_id": conn,
        "external_item_id": None,
        "sync_run_id": None,
        "provider_item_id": "item-1",
        "conflict_type": "permission_revoked",
        "status": "open",
        "conflict_detail_json": None,
        "resolved_by_user_id": None,
        "resolved_at": None,
        "resolution_strategy": None,
        "created_at": NOW,
        "updated_at": NOW,
    }
    base.update(kw)
    return SimpleNamespace(**base)


class FakeConflictRepo:
    conflicts: ClassVar[list[Any]] = []
    seen: ClassVar[dict[str, Any]] = {}

    async def list_conflicts(self, session: Any, **kw: Any) -> tuple[list[Any], int]:
        FakeConflictRepo.seen = kw
        return FakeConflictRepo.conflicts, 41

    async def get_conflict(self, session: Any, *, organization_id: UUID, conflict_id: UUID) -> Any:
        for item in FakeConflictRepo.conflicts:
            if item.id == conflict_id and item.organization_id == organization_id:
                return item
        return None

    async def resolve_conflict(self, session: Any, *, conflict: Any, **kw: Any) -> Any:
        conflict.status = kw["status"]
        conflict.resolved_by_user_id = kw["resolved_by_user_id"]
        conflict.resolved_at = NOW
        conflict.resolution_strategy = kw["resolution_strategy"]
        return conflict


@pytest.mark.asyncio
async def test_list_and_resolve_conflicts(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connectors_repo_module, "ConnectorRepository", FakeConflictRepo)
    admin, org = await _principal(db_session)
    conn = uuid4()
    conflict = _conflict(conn, org.id, conflict_detail_json={"reason": "acl"})
    FakeConflictRepo.conflicts = [conflict]

    listed = await client.get(
        f"{BASE}/{conn}/conflicts?status=open&limit=10&offset=5", headers=_h(admin, org)
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 41
    assert listed.json()["items"][0]["conflict_detail"] == {"reason": "acl"}
    assert FakeConflictRepo.seen["status"] == "open"
    assert (FakeConflictRepo.seen["limit"], FakeConflictRepo.seen["offset"]) == (10, 5)
    assert FakeConflictRepo.seen["organization_id"] == org.id

    url = f"{BASE}/{conn}/conflicts/{conflict.id}/resolve"
    wrong_conn = await client.post(
        f"{BASE}/{uuid4()}/conflicts/{conflict.id}/resolve",
        json={"resolution": "resolved"},
        headers=_h(admin, org),
    )
    unknown = await client.post(
        f"{BASE}/{conn}/conflicts/{uuid4()}/resolve",
        json={"resolution": "resolved"},
        headers=_h(admin, org),
    )
    bad_input = await client.post(url, json={"resolution": "maybe"}, headers=_h(admin, org))
    assert wrong_conn.status_code == 404
    assert unknown.status_code == 404
    assert unknown.json()["detail"] == "conflict not found"
    assert bad_input.status_code == 422

    resolved = await client.post(
        url,
        json={"resolution": "dismissed", "resolution_strategy": "acknowledge"},
        headers=_h(admin, org),
    )
    assert resolved.status_code == 200, resolved.text
    body = resolved.json()
    assert body["status"] == "dismissed"
    assert body["resolution_strategy"] == "acknowledge"
    assert body["resolved_by_user_id"] == str(admin.id)

    again = await client.post(url, json={"resolution": "resolved"}, headers=_h(admin, org))
    assert again.status_code == 409
    assert again.json()["detail"] == "conflict is already dismissed"
