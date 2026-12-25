"""Organization-aware routing from the real entry points (1.1.0, R11-07).

The routing tests set ``tenant_context_scope`` directly. These tests prove that the entry
points set it on their own: an authenticated HTTP request (auth dependency, then route) and
the Celery tasks that call models (ingestion stages, document tasks, evaluation runs).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession
from test_provider_routing_r11_07 import FakeEmbedding, FakeResolver, FakeStreamingChat

from app.auth.factory import get_auth_provider
from app.auth.token_codec import create_app_access_token
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.db.tenant_context import get_current_tenant_id, tenant_context_scope
from app.domains.ai.providers.client_cache import OrgProviderClients
from app.domains.ai.providers.factory import ProviderFactory
from app.domains.ai.providers.protocols import EmbeddingRequest
from app.interfaces.http import model_provider_diagnostics
from app.main import app
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User
from app.workers import document_tasks
from app.workers.async_runtime import run_async
from app.workers.evaluation import tasks as evaluation_tasks_module
from app.workers.ingestion import task_base
from app.workers.ingestion import tasks as ingest_tasks
from app.workers.ingestion.stages.base import StageName

SECRET = "test-secret"


@pytest.fixture(autouse=True)
def _no_tenant_leak() -> Iterator[None]:
    """Each test starts and ends without a bound tenant."""
    with tenant_context_scope(None):
        yield


@pytest.fixture
def routed(monkeypatch: pytest.MonkeyPatch) -> tuple[ProviderFactory, FakeResolver]:
    """A routed factory with fake SDK clients: each org client answers with its key."""
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    monkeypatch.setattr(settings, "llm_default_provider", "openai")
    monkeypatch.setattr(settings, "embedding_default_provider", "openai")

    def build(
        factory: ProviderFactory, provider: str, api_key: str, base_url: str | None = None
    ) -> OrgProviderClients:
        return OrgProviderClients(chat=FakeStreamingChat(api_key), embedding=FakeEmbedding(api_key))

    monkeypatch.setattr("app.domains.ai.providers.factory.build_org_clients", build)
    factory = ProviderFactory()
    resolver = FakeResolver()
    factory.resolver = resolver
    factory._chat_providers["openai"] = FakeStreamingChat("platform")
    factory._embedding_providers["openai"] = FakeEmbedding("platform")
    return factory, resolver


# --- HTTP: auth dependency, then route ------------------------------------------------------


@pytest_asyncio.fixture
async def client(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr(SECRET))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    get_auth_provider.cache_clear()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            yield c
    finally:
        app.dependency_overrides.clear()
        get_auth_provider.cache_clear()


async def _admin_token(db: AsyncSession) -> tuple[UUID, str]:
    org = Organization(name="Routing Org", slug=f"r1107-ep-{uuid4().hex[:8]}")
    user = User(email=f"r1107-{uuid4().hex[:8]}@test.com", display_name="Admin")
    db.add_all([org, user])
    await db.flush()
    db.add(
        OrganizationMember(
            organization_id=org.id, user_id=user.id, role=OrganizationRole.admin.value
        )
    )
    await db.flush()
    token = create_app_access_token(
        user_id=str(user.id),
        organization_id=str(org.id),
        role=OrganizationRole.admin.value,
        secret=SecretStr(SECRET),
        issuer="rudix-test",
        audience="rudix-test-audience",
    )
    return org.id, token


@pytest.mark.isolation
async def test_http_request_routes_the_probe_to_the_callers_org_key(
    client: AsyncClient,
    db_session: AsyncSession,
    routed: tuple[ProviderFactory, FakeResolver],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, resolver = routed
    monkeypatch.setattr(model_provider_diagnostics, "default_provider_factory", factory)
    org_a, token_a = await _admin_token(db_session)
    org_b, token_b = await _admin_token(db_session)
    resolver.keys[org_a] = {"openai": (1, "key-a")}
    resolver.keys[org_b] = {"openai": (1, "key-b")}

    for token in (token_a, token_b, token_a):
        for provider_key in ("chat", "embeddings"):
            response = await client.post(
                "/api/v1/admin/model-providers/test",
                json={"provider_key": provider_key},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert response.status_code == 200
            body = response.json()
            assert body["status"] == "ok"
            assert "key-" not in response.text

    # Each request resolved and loaded only its own organization's key; the platform
    # clients were never called.
    assert [org for org, _ in resolver.loads] == [org_a, org_b]
    assert resolver.touched == [org_a, org_a, org_b, org_b, org_a, org_a]
    assert factory._chat_providers["openai"].requests == []  # type: ignore[attr-defined]


# --- Celery: tasks bind the tenant before the routed provider runs --------------------------


def _embed_key(factory: ProviderFactory) -> str:
    """What a task body does: run the routed embedding provider on the worker loop."""
    request = EmbeddingRequest(texts=["t"], model="m")
    return run_async(factory.get_embedding_provider().embed(request)).model


@pytest.mark.isolation
def test_ingestion_stage_task_uses_the_org_key_of_its_message(
    routed: tuple[ProviderFactory, FakeResolver], monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, resolver = routed
    org_a, org_b = uuid4(), uuid4()
    resolver.keys[org_a] = {"openai": (1, "key-a")}
    resolver.keys[org_b] = {"openai": (1, "key-b")}
    seen: list[tuple[UUID | None, str]] = []

    def _body(task: Any, **kwargs: Any) -> dict[str, Any]:
        seen.append((get_current_tenant_id(), _embed_key(factory)))
        return {"status": "ok"}

    monkeypatch.setattr(ingest_tasks, "run_stage_task", _body)
    embed = ingest_tasks.STAGE_TASKS[StageName.embed]
    for org in (org_a, org_b):
        embed(document_id=str(uuid4()), run_id="r", claim_token="c", organization_id=str(org))
    assert seen == [(org_a, "key-a"), (org_b, "key-b")]
    assert get_current_tenant_id() is None


@pytest.mark.isolation
def test_document_tasks_use_the_org_key_even_for_a_message_with_only_a_document_id(
    routed: tuple[ProviderFactory, FakeResolver], monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, resolver = routed
    org_a, org_b = uuid4(), uuid4()
    resolver.keys[org_a] = {"openai": (1, "key-a")}
    resolver.keys[org_b] = {"openai": (1, "key-b")}
    owner = {"doc-a": str(org_a)}
    seen: list[tuple[str, UUID | None, str]] = []

    def _record(name: str) -> Any:
        def _body(*args: Any, **kwargs: Any) -> dict[str, Any]:
            seen.append((name, get_current_tenant_id(), _embed_key(factory)))
            return {"status": "ok"}

        return _body

    monkeypatch.setattr(document_tasks, "ensure_document_tenant", lambda *_: None)
    monkeypatch.setattr(task_base, "_resolve_missing_tenant", lambda doc: owner.get(str(doc)))
    monkeypatch.setattr(document_tasks, "run_document_task", _record("process"))
    monkeypatch.setattr(document_tasks, "run_reindex_task", _record("reindex"))
    monkeypatch.setattr(document_tasks, "run_graph_reindex_task", _record("graph"))

    # Messages published before 0.6.0 carry only the document id: the tenant is resolved.
    document_tasks.process_document("doc-a")
    document_tasks.reindex_document("doc-a")
    document_tasks.reindex_document_graph("doc-b", organization_id=str(org_b))
    assert seen == [
        ("process", org_a, "key-a"),
        ("reindex", org_a, "key-a"),
        ("graph", org_b, "key-b"),
    ]


@pytest.mark.isolation
def test_evaluation_run_uses_the_org_key_of_its_message(
    routed: tuple[ProviderFactory, FakeResolver], monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, resolver = routed
    org_a = uuid4()
    resolver.keys[org_a] = {"openai": (1, "key-a")}
    seen: list[tuple[UUID | None, str]] = []

    async def _run_async(*_: Any, **__: Any) -> dict[str, Any]:
        request = EmbeddingRequest(texts=["t"], model="m")
        key = (await factory.get_embedding_provider().embed(request)).model
        seen.append((get_current_tenant_id(), key))
        return {
            "all_questions_failed": False,
            "question_total_count": 1,
            "question_success_count": 1,
            "question_failure_count": 0,
        }

    facade = evaluation_tasks_module.facade()
    monkeypatch.setattr(facade, "get_evaluation_status", lambda *_: "queued")
    monkeypatch.setattr(facade, "set_evaluation_status", lambda *_, **__: True)
    monkeypatch.setattr(facade, "_run_evaluation_async", _run_async)
    # The engine choice reads the stored run; there is none here.
    monkeypatch.setattr(evaluation_tasks_module, "_selected_engine", lambda *_: "v1")
    monkeypatch.setattr(facade, "_record_worker_audit", lambda **_: None)
    monkeypatch.setattr(evaluation_tasks_module, "_notify_final", lambda **_: None)

    result = facade.run_evaluation(str(uuid4()), organization_id=str(org_a))
    assert result["status"] == "completed"
    assert seen == [(org_a, "key-a")]
