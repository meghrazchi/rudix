# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.connectors.services.sync_engine import ConnectorSyncEngine
from app.domains.graph.services.graph_service import GraphService
from app.models.enums import OrganizationRole
from app.models.usage import UsageEvent

pytest_plugins = ["tests.cov_http3_support"]


def test_service_factories_build_their_services() -> None:
    from app.interfaces.http import (
        admin_graph_entities,
        admin_graph_provenance,
        admin_graph_relations,
        connector_sync,
    )

    for module in (admin_graph_entities, admin_graph_provenance, admin_graph_relations):
        assert isinstance(module._graph_service(), GraphService)
    assert isinstance(connector_sync._engine(), ConnectorSyncEngine)


@pytest.mark.asyncio
async def test_graph_migrate_reports_failed_migrations_as_503(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.interfaces.http import admin_graph_schema

    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)

    async def failing() -> Any:
        return SimpleNamespace(failed="0002_constraint", success=[], applied=[])

    monkeypatch.setattr(admin_graph_schema, "run_graph_migrations", failing)
    resp = await cov_client.post("/api/v1/admin/graph/migrate", headers=headers)
    assert resp.status_code == 503
    assert resp.json()["detail"] == "0002_constraint"


@pytest.mark.asyncio
async def test_onboarding_org_lookup_is_404_for_unknown_org(db_session: AsyncSession) -> None:
    from app.interfaces.http.admin_onboarding import _get_org

    with pytest.raises(HTTPException) as exc:
        await _get_org(db_session, uuid4())
    assert (exc.value.status_code, exc.value.detail) == (404, "Organization not found")


@pytest.mark.asyncio
async def test_scim_get_returns_config_after_enable(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.owner)
    assert (await cov_client.get("/api/v1/admin/scim", headers=headers)).json() is None
    assert (await cov_client.post("/api/v1/admin/scim/enable", headers=headers)).status_code == 201
    got = await cov_client.get("/api/v1/admin/scim", headers=headers)
    assert got.status_code == 200
    body = got.json()
    assert body["organization_id"] == str(org.id)
    assert body["enabled"] is True
    assert "bearer_token" not in body


def test_billing_org_helper_requires_organization() -> None:
    from app.interfaces.http.billing import _org_id

    org = uuid4()
    assert _org_id(SimpleNamespace(organization_id=str(org))) == org  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="organization context required"):
        _org_id(SimpleNamespace(organization_id=None))  # type: ignore[arg-type]


def test_ip_address_is_none_without_forwarded_header_or_client() -> None:
    from app.interfaces.http.auth_common import _ip_address_from_request

    assert _ip_address_from_request(None) is None
    bare = SimpleNamespace(headers=Headers({}), client=None)
    assert _ip_address_from_request(bare) is None  # type: ignore[arg-type]
    hostless = SimpleNamespace(headers=Headers({}), client=SimpleNamespace(host=""))
    assert _ip_address_from_request(hostless) is None  # type: ignore[arg-type]
    fwd = SimpleNamespace(headers=Headers({"x-forwarded-for": "1.2.3.4, 5.6.7.8"}), client=None)
    assert _ip_address_from_request(fwd) == "1.2.3.4"  # type: ignore[arg-type]


def test_safe_next_path_rejects_control_characters() -> None:
    from app.interfaces.http.auth_sso import DEFAULT_NEXT_PATH, safe_next_path

    assert safe_next_path("/dashboard") == "/dashboard"
    assert safe_next_path("/a\nb") == DEFAULT_NEXT_PATH
    assert safe_next_path("/a\x7fb") == DEFAULT_NEXT_PATH
    assert safe_next_path("//evil.test") == DEFAULT_NEXT_PATH


@pytest.mark.asyncio
async def test_trust_analytics_averages_verification_support(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    for score in (0.5, 1.0):
        db_session.add(
            UsageEvent(
                organization_id=org.id,
                user_id=user.id,
                event_type="trust.answer_metrics",
                metadata_json={"verification_support_score": score, "confidence_score": 0.9},
            )
        )
    await db_session.commit()
    resp = await cov_client.get("/api/v1/admin/trust-analytics", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_answers"] == 2
    assert body["avg_verification_support_score"] == pytest.approx(0.75)


@pytest.mark.asyncio
async def test_realtime_stream_requires_organization_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.interfaces.http.events import stream_events

    class _Db:
        async def commit(self) -> None:
            return None

    monkeypatch.setattr(settings, "realtime_events_enabled", True)
    principal = SimpleNamespace(organization_id=None, user_id=str(uuid4()))
    with pytest.raises(HTTPException) as exc:
        await stream_events(SimpleNamespace(), principal, _Db())  # type: ignore[arg-type]
    assert exc.value.status_code == 403
    assert exc.value.detail == "No active organization context for principal"


@pytest.mark.asyncio
async def test_model_profile_delete_unknown_task_profile_is_404(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    from app.interfaces.http import model_profiles

    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    task = next(iter(model_profiles.TaskType)).value
    resp = await cov_client.delete(f"/api/v1/model-profiles/{task}", headers=headers)
    assert resp.status_code == 404
    assert resp.json()["detail"] == f"No profile configured for task type '{task}'"


@pytest.mark.asyncio
async def test_graph_entity_detail_404_when_entity_missing(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.interfaces.http import graph_explorer

    _, _, headers = await seed_principal(db_session, OrganizationRole.member)

    class _Svc:
        def is_available(self) -> bool:
            return True

        async def get_entity_detail(self, **_kwargs: Any) -> None:
            return None

    monkeypatch.setattr(graph_explorer, "_graph_service", lambda: _Svc())
    resp = await cov_client.get("/api/v1/graph/entities/ent-1", headers=headers)
    assert resp.status_code == 404
    assert resp.json()["detail"] == "entity_not_found"


@pytest.mark.asyncio
async def test_shared_session_404_when_chat_session_was_deleted(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.interfaces.http import chat_shares

    _, _, headers = await seed_principal(db_session, OrganizationRole.member)

    async def _share(*_a: Any, **_k: Any) -> Any:
        return SimpleNamespace(chat_session_id=uuid4())

    monkeypatch.setattr(chat_shares.share_repository, "get_chat_share_by_token", _share)
    resp = await cov_client.get("/api/v1/chat/shared/some-token", headers=headers)
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Share link not found, expired, or revoked."


@pytest.mark.asyncio
async def test_chat_tools_availability_rejects_missing_or_malformed_organization() -> None:
    from app.interfaces.http.admin_chat_tools import get_chat_tools_availability

    for org in (None, "not-a-uuid"):
        with pytest.raises(HTTPException) as exc:
            await get_chat_tools_availability(
                SimpleNamespace(organization_id=org),  # type: ignore[arg-type]
                None,
                None,  # type: ignore[arg-type]
            )
        assert exc.value.status_code == 403


def test_session_and_mfa_uuid_helpers_ignore_malformed_values() -> None:
    from app.interfaces.http.auth_mfa import _org_uuid
    from app.interfaces.http.security_sessions import _current_session

    good = uuid4()
    assert _current_session(SimpleNamespace(auth_session_id=str(good))) == good  # type: ignore[arg-type]
    assert _current_session(SimpleNamespace(auth_session_id="nope")) is None  # type: ignore[arg-type]
    assert _current_session(SimpleNamespace(auth_session_id=None)) is None  # type: ignore[arg-type]
    assert _org_uuid(SimpleNamespace(organization_id=str(good))) == good  # type: ignore[arg-type]
    assert _org_uuid(SimpleNamespace(organization_id="nope")) is None  # type: ignore[arg-type]
    assert _org_uuid(SimpleNamespace(organization_id=None)) is None  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_mfa_unknown_principal_user_is_401(db_session: AsyncSession) -> None:
    from app.interfaces.http.auth_mfa import _app_user

    principal = AuthenticatedPrincipal(user_id=str(uuid4()), auth_provider="app")
    with pytest.raises(HTTPException) as exc:
        await _app_user(db_session, principal)  # type: ignore[arg-type]
    assert (exc.value.status_code, exc.value.detail) == (401, "Unknown principal")
    foreign = AuthenticatedPrincipal(user_id=str(uuid4()), auth_provider="oidc")
    with pytest.raises(HTTPException) as unavailable:
        await _app_user(db_session, foreign)
    assert unavailable.value.status_code == 409
