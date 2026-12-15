"""Organization lifecycle state (1.7.0, R17-03): service, dependency, login, schedulers."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.factory import get_auth_provider
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.domains.admin.repositories.retention import RetentionRepository
from app.domains.portability.services import org_lifecycle as lc
from app.interfaces.http.auth import _select_active_membership
from app.main import app
from app.models.enums import OrganizationRole
from app.models.organization import Organization, OrganizationLifecycleState
from tests.test_workspace_portability_f186 import _headers, _seed_user

State = OrganizationLifecycleState


def _organization(state: str) -> Organization:
    return Organization(name="Org", slug=f"org-{uuid4().hex[:8]}", lifecycle_state=state)


# ---------------------------------------------------------------- pure helpers


@pytest.mark.parametrize(
    ("state", "selectable"),
    [
        ("active", True),
        ("read_only", True),
        ("importing", False),
        ("import_failed", False),
        ("garbage", True),  # unknown values fail safe to read_only, which is selectable
    ],
)
def test_is_selectable(state: str, selectable: bool) -> None:
    assert lc.is_selectable(state) is selectable


def test_coerce_state_unknown_is_read_only() -> None:
    assert lc.coerce_state("nope") == State.read_only
    assert lc.coerce_state("active") == State.active


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "get"])
@pytest.mark.parametrize("state", [s.value for s in State])
def test_safe_methods_are_never_blocked(state: str, method: str) -> None:
    assert lc.write_block_for(state, method, "/api/v1/documents") is None


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_active_is_never_blocked(method: str) -> None:
    assert lc.write_block_for("active", method, "/api/v1/documents") is None


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_read_only_blocks_writes_with_403(method: str) -> None:
    blocked = lc.write_block_for("read_only", method, "/api/v1/documents")
    assert blocked is not None
    assert (blocked.status_code, blocked.code) == (403, "organization_read_only")


@pytest.mark.parametrize("state", ["importing", "import_failed"])
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_importing_blocks_writes_with_409(state: str, method: str) -> None:
    blocked = lc.write_block_for(state, method, "/api/v1/documents")
    assert blocked is not None
    assert (blocked.status_code, blocked.code) == (409, "organization_importing")


@pytest.mark.parametrize("state", ["read_only", "importing"])
def test_portability_routes_stay_writable(state: str) -> None:
    for path in ("/api/v1/admin/portability/exports", "/api/v1/admin/portability"):
        assert lc.write_block_for(state, "POST", path) is None
    assert lc.write_block_for(state, "POST", "/api/v1/admin/portability-x") is not None


def test_selectable_memberships_filters_by_organization_state() -> None:
    def member(state: str | None) -> SimpleNamespace:
        org = None if state is None else SimpleNamespace(lifecycle_state=state)
        return SimpleNamespace(organization=org)

    kept = lc.selectable_memberships(
        [member("active"), member("importing"), member("import_failed"), member("read_only")]
    )
    assert [m.organization.lifecycle_state for m in kept] == ["active", "read_only"]
    assert len(lc.selectable_memberships([member(None)])) == 1


def test_select_active_membership_skips_importing_organizations() -> None:
    from fastapi import HTTPException

    def member(state: str) -> SimpleNamespace:
        org_id = uuid4()
        return SimpleNamespace(
            organization_id=org_id, organization=SimpleNamespace(lifecycle_state=state)
        )

    importing, active = member("importing"), member("active")
    user = SimpleNamespace(
        memberships=[importing, active], organization_id=importing.organization_id
    )
    assert _select_active_membership(user, organization_id=None) is active  # type: ignore[arg-type]
    chosen = _select_active_membership(user, organization_id=str(active.organization_id))  # type: ignore[arg-type]
    assert chosen is active
    with pytest.raises(HTTPException) as denied:
        _select_active_membership(user, organization_id=str(importing.organization_id))  # type: ignore[arg-type]
    assert denied.value.status_code == 403
    only_importing = SimpleNamespace(memberships=[importing], organization_id=None)
    with pytest.raises(HTTPException) as none_left:
        _select_active_membership(only_importing, organization_id=None)  # type: ignore[arg-type]
    assert none_left.value.status_code == 403
    assert new_state() == "importing"


def new_state() -> str:
    return lc.new_import_organization_state()


# ------------------------------------------------------------------ transitions


async def _persist(session: AsyncSession, state: str) -> Organization:
    organization = _organization(state)
    session.add(organization)
    await session.commit()
    return organization


@pytest.mark.asyncio
async def test_new_organizations_default_to_active(db_session: AsyncSession) -> None:
    organization = Organization(name="Plain", slug=f"plain-{uuid4().hex[:6]}")
    db_session.add(organization)
    await db_session.commit()
    assert await lc.get_state(db_session, organization.id) == State.active
    assert await lc.get_state(db_session, uuid4()) is None


@pytest.mark.asyncio
async def test_transition_table(db_session: AsyncSession) -> None:
    org = await _persist(db_session, "importing")
    assert await lc.mark_import_failed(db_session, org.id) == State.importing
    assert await lc.get_state(db_session, org.id) == State.import_failed
    assert await lc.retry_import(db_session, org.id) == State.import_failed
    assert await lc.complete_import(db_session, org.id) == State.importing
    assert await lc.set_read_only(db_session, org.id) == State.active
    assert await lc.release_read_only(db_session, org.id) == State.read_only
    assert await lc.get_state(db_session, org.id) == State.active


@pytest.mark.asyncio
async def test_illegal_and_missing_transitions_raise(db_session: AsyncSession) -> None:
    org = await _persist(db_session, "active")
    with pytest.raises(lc.OrganizationLifecycleError):
        await lc.complete_import(db_session, org.id)
    with pytest.raises(lc.OrganizationLifecycleError):
        await lc.release_read_only(db_session, org.id)
    with pytest.raises(lc.OrganizationLifecycleError):
        await lc.set_read_only(db_session, uuid4())
    # moving to a state the table does not allow from the current one
    with pytest.raises(lc.OrganizationLifecycleError):
        await lc.transition(db_session, org.id, to=State.importing, allowed_from=[State.active])


@pytest.mark.asyncio
async def test_concurrent_change_is_detected(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await _persist(db_session, "active")

    async def stale(session: AsyncSession, organization_id: object) -> State:
        await session.execute(
            text("UPDATE organizations SET lifecycle_state='read_only' WHERE id = :i"),
            {"i": str(organization_id).replace("-", "")},
        )
        return State.active

    monkeypatch.setattr(lc, "get_state", stale)
    with pytest.raises(lc.OrganizationLifecycleError, match="concurrently"):
        await lc.set_read_only(db_session, org.id)


# --------------------------------------------------------------------- schedulers


@pytest.mark.asyncio
async def test_active_filters_and_retention_listing_skip_other_states(
    db_session: AsyncSession,
) -> None:
    orgs = {s.value: await _persist(db_session, s.value) for s in State}
    active_ids = await lc.list_active_organization_ids(db_session)
    assert orgs["active"].id in active_ids
    for name in ("importing", "import_failed", "read_only"):
        assert orgs[name].id not in active_ids
    retention_ids = await RetentionRepository().list_organization_ids(db_session)
    assert orgs["active"].id in retention_ids
    assert orgs["importing"].id not in retention_ids
    clause = lc.organization_is_active_clause(Organization.id)
    rows = (await db_session.execute(select(Organization.id).where(clause))).scalars().all()
    assert orgs["read_only"].id not in rows and orgs["active"].id in rows


@pytest.mark.asyncio
async def test_connector_poll_skips_non_active_organizations(db_session: AsyncSession) -> None:
    from datetime import UTC, datetime

    from app.domains.connectors.services.sync.schedule import due_jobs_statement
    from app.models.connector_sync import ConnectorSyncJob  # noqa: F401  (mapper)

    stmt = due_jobs_statement(datetime.now(UTC), limit=5, postgres=False)
    assert "lifecycle_state" in str(stmt)


# ------------------------------------------------------------- request dependency


@pytest_asyncio.fixture
async def client(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> AsyncClient:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    get_auth_provider.cache_clear()

    async def _session() -> AsyncSession:
        yield db_session  # type: ignore[misc]

    app.dependency_overrides[get_db_session] = _session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as http:
        yield http
    app.dependency_overrides.clear()


async def _set_state(session: AsyncSession, organization: Organization, state: str) -> None:
    organization.lifecycle_state = state
    await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "status_code", "code"),
    [
        ("active", 201, None),
        ("read_only", 403, "organization_read_only"),
        ("importing", 409, "organization_importing"),
        ("import_failed", 409, "organization_importing"),
    ],
)
async def test_write_requests_follow_the_lifecycle_state(
    client: AsyncClient,
    db_session: AsyncSession,
    state: str,
    status_code: int,
    code: str | None,
) -> None:
    user, organization = await _seed_user(db_session, role=OrganizationRole.admin)
    await _set_state(db_session, organization, state)
    response = await client.post(
        "/api/v1/collections",
        headers=_headers(user, organization),
        json={"name": "Handbook"},
    )
    assert response.status_code == status_code
    if code is not None:
        assert "organization" in response.text
        body = response.json()
        detail = body.get("detail", body)
        assert code in str(detail)


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["read_only", "importing", "import_failed"])
async def test_reads_still_work_in_every_state(
    client: AsyncClient, db_session: AsyncSession, state: str
) -> None:
    user, organization = await _seed_user(db_session, role=OrganizationRole.admin)
    await _set_state(db_session, organization, state)
    response = await client.get("/api/v1/collections", headers=_headers(user, organization))
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_portability_route_is_writable_in_a_read_only_organization(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user, organization = await _seed_user(db_session, role=OrganizationRole.admin)
    await _set_state(db_session, organization, "read_only")
    response = await client.post(
        "/api/v1/admin/portability/exports",
        headers=_headers(user, organization),
        json={"sections": ["collections"]},
    )
    assert response.status_code not in (403, 409) or "organization_read_only" not in response.text


@pytest.mark.asyncio
async def test_requests_without_organization_or_with_bad_id_skip_the_check() -> None:
    from app.auth import dependencies as dep

    class _Request:
        method = "POST"
        url = SimpleNamespace(path="/x")

    no_org = SimpleNamespace(organization_id=None)
    await dep._enforce_organization_lifecycle(_Request(), no_org, None)  # type: ignore[arg-type]
    bad = SimpleNamespace(organization_id="not-a-uuid")
    await dep._enforce_organization_lifecycle(_Request(), bad, None)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_enforce_request_unknown_organization_is_allowed(db_session: AsyncSession) -> None:
    assert await lc.enforce_request(db_session, uuid4(), method="POST", path="/api/v1/x") is None
