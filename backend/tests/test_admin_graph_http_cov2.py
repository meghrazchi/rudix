# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.interfaces.http import admin_graph_entities, admin_graph_relations
from app.main import app
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/graph"


class _FakeGraph:
    def __init__(self) -> None:
        self.entity: dict[str, Any] | None = None
        self.relation_error: Exception | None = None

    async def upsert_entity(self, **_kwargs: Any) -> None:
        return None

    async def get_entity(self, **_kwargs: Any) -> dict[str, Any] | None:
        return self.entity

    async def create_relation_with_evidence(self, **_kwargs: Any) -> None:
        if self.relation_error is not None:
            raise self.relation_error

    async def list_relations(self, **_kwargs: Any) -> list[dict[str, Any]]:
        return []


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> Any:
    fake = _FakeGraph()
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(admin_graph_entities, "_graph_service", lambda: fake)
    app.dependency_overrides[admin_graph_relations._graph_service] = lambda: fake
    yield fake
    app.dependency_overrides.pop(admin_graph_relations._graph_service, None)


@pytest.mark.asyncio
async def test_entity_upsert_is_503_when_the_graph_cannot_return_it(
    cov_client: AsyncClient, db_session: AsyncSession, graph: _FakeGraph
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    resp = await cov_client.post(
        f"{BASE}/entities",
        headers=headers,
        json={"entity_id": "e1", "entity_type": "Person", "canonical_name": "Ada"},
    )
    assert resp.status_code == 503
    assert resp.json()["detail"] == "graph_unavailable"


@pytest.mark.asyncio
async def test_resolution_candidates_need_a_query(
    cov_client: AsyncClient, db_session: AsyncSession, graph: _FakeGraph
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    resp = await cov_client.get(f"{BASE}/entity-resolution/candidates", headers=headers)
    assert resp.status_code == 422
    assert resp.json()["detail"] == "resolution_query_required"


@pytest.mark.asyncio
async def test_relation_listing_rejects_unknown_relation_type(
    cov_client: AsyncClient, db_session: AsyncSession, graph: _FakeGraph
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    resp = await cov_client.get(f"{BASE}/relations", headers=headers, params={"rel_type": "BOGUS"})
    assert resp.status_code == 422
    assert resp.json()["detail"].startswith("Invalid rel_type 'BOGUS'")
    status = await cov_client.get(f"{BASE}/relations", headers=headers, params={"status": "nope"})
    assert status.status_code == 422
    assert status.json()["detail"].startswith("Invalid status 'nope'")
    assert (await cov_client.get(f"{BASE}/relations", headers=headers)).json() == []


@pytest.mark.asyncio
async def test_relation_creation_maps_service_value_errors_to_422(
    cov_client: AsyncClient, db_session: AsyncSession, graph: _FakeGraph
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    graph.relation_error = ValueError("unknown entity e9")
    rel_type = sorted(admin_graph_relations.RELATIONSHIP_TYPES)[0]
    resp = await cov_client.post(
        f"{BASE}/relations",
        headers=headers,
        json={
            "from_entity_id": "e1",
            "to_entity_id": "e9",
            "rel_type": rel_type,
            "relation_id": "r1",
            "evidence_text": "stated in the policy",
        },
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "unknown entity e9"
