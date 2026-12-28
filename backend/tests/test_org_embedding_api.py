"""Owner embedding settings (1.1.0, R11-08): service rules and the HTTP API.

GET/PUT /admin/vector-index/embedding: owner only, 404 while organization keys are off,
validation codes, the Anthropic-only message, a switch that creates one building generation
and its re-embed dispatch, and organization isolation.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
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

from app.application import outbox
from app.application.admin import org_embedding
from app.auth.factory import get_auth_provider
from app.auth.token_codec import create_app_access_token
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.domains.ai.providers.context import CredentialSource
from app.domains.ai.providers.credential_resolver import ResolvedCredential, ResolvedRoute
from app.domains.ai.providers.errors import ProviderNotAllowedError, ProviderNotConfiguredError
from app.domains.vector_index.schemas.org_embedding import OrgEmbeddingChangeRequest
from app.domains.vector_index.services import org_embedding_service as service
from app.domains.vector_index.services.org_embedding_service import OrgEmbeddingChangeError
from app.main import app
from app.models.document import Document
from app.models.enums import OrganizationRole
from app.models.org_embedding_generation import OrgEmbeddingGeneration
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.outbox import OutboxMessage
from app.models.user import User

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]

URL = "/api/v1/admin/vector-index/embedding"
GEMINI_MODEL = "gemini-org-embed"


class FakeResolver:
    """Key source per provider; a missing provider has no usable key."""

    def __init__(self, sources: dict[str, str | Exception]) -> None:
        self.sources = sources
        self.calls: list[tuple[UUID, str]] = []

    async def resolve(self, ctx: Any, provider: str) -> ResolvedRoute:
        self.calls.append((ctx.organization_id, provider))
        source = self.sources.get(provider)
        if isinstance(source, Exception):
            raise source
        if source is None:
            raise ProviderNotConfiguredError("no_credential")
        return ResolvedRoute(
            credential=ResolvedCredential(provider=provider, source=CredentialSource(source)),
            state=None,
        )


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    monkeypatch.setattr(settings, "qdrant_collection_alias", None)
    monkeypatch.setattr(settings, "embedding_default_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("sk-test"))
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr("gemini-test"))
    monkeypatch.setattr(settings, "anthropic_api_key", None)
    monkeypatch.setattr(settings, "gemini_embedding_models", f"{GEMINI_MODEL}:6")
    monkeypatch.setattr(
        settings,
        "openai_embedding_models",
        f"{settings.openai_embedding_model}:{settings.qdrant_vector_size},big-embed:3072",
    )


@pytest.fixture
def resolver(monkeypatch: pytest.MonkeyPatch) -> FakeResolver:
    fake = FakeResolver({"openai": "platform", "gemini": "organization"})
    monkeypatch.setattr(service, "_resolver", lambda: fake)
    return fake


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    sent: list[Any] = []
    monkeypatch.setattr(outbox, "_publish", lambda dispatch: sent.append(dispatch) or "ok")
    return sent


@pytest_asyncio.fixture
async def client(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    get_auth_provider.cache_clear()

    async def _override() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


async def _seed_org(
    session: AsyncSession, role: OrganizationRole = OrganizationRole.owner, *, indexed: int = 1
) -> tuple[Organization, User]:
    suffix = uuid4().hex[:8]
    org = Organization(name=f"Org {suffix}", slug=f"org-{suffix}")
    session.add(org)
    await session.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"user-{suffix}",
        email=f"user-{suffix}@example.com",
        display_name="Owner",
    )
    session.add(user)
    await session.flush()
    session.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role.value))
    for index in range(indexed):
        session.add(
            Document(
                organization_id=org.id,
                uploaded_by_user_id=user.id,
                filename=f"doc-{index}.txt",
                file_type="txt",
                storage_bucket="documents",
                storage_object_key=f"uploads/{org.id}/{uuid4()}.txt",
                status="indexed",
            )
        )
    await session.flush()
    return org, user


def _headers(user: User, org: Organization, role: OrganizationRole) -> dict[str, str]:
    token = create_app_access_token(
        user_id=str(user.id), organization_id=str(org.id), role=role.value
    )
    return {"Authorization": f"Bearer {token}", "X-Organization-ID": str(org.id)}


async def _generations(session: AsyncSession, org_id: UUID) -> list[OrgEmbeddingGeneration]:
    rows = await session.execute(
        select(OrgEmbeddingGeneration)
        .where(OrgEmbeddingGeneration.organization_id == org_id)
        .order_by(OrgEmbeddingGeneration.generation)
    )
    return list(rows.scalars())


# --- validation ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("provider", "model", "code"),
    [
        ("anthropic", "claude", "embeddings_not_supported"),
        ("local", "nomic", "provider_not_supported"),
        ("gemini", "unknown-model", "model_not_in_catalogue"),
    ],
)
async def test_validate_choice_rejects_with_safe_codes(
    provider: str, model: str, code: str
) -> None:
    with pytest.raises(OrgEmbeddingChangeError) as caught:
        service.validate_choice(provider, model)
    assert caught.value.code == code and caught.value.status_code == 422


async def test_validate_choice_reads_the_dimension_from_the_catalogue() -> None:
    identity = service.validate_choice(" Gemini ", f" {GEMINI_MODEL} ")
    assert identity == service.Identity("gemini", GEMINI_MODEL, 6)


async def test_key_availability_reports_safe_reasons(monkeypatch: pytest.MonkeyPatch) -> None:
    org = uuid4()
    resolver = FakeResolver(
        {"gemini": ProviderNotAllowedError("detail"), "openai": "platform", "local": "platform"}
    )
    assert await service.key_availability(org, "gemini", resolver=resolver) == (
        service.KeyAvailability(available=False, reason="provider_not_allowed")
    )
    assert (await service.key_availability(org, "local", resolver=resolver)).available
    monkeypatch.setattr(settings, "openai_api_key", None)
    assert await service.key_availability(org, "openai", resolver=resolver) == (
        service.KeyAvailability(available=False, reason="no_credential")
    )
    resolver.sources["anthropic"] = "platform"
    assert not (await service.key_availability(org, "anthropic", resolver=resolver)).available


# --- status ----------------------------------------------------------------------------


async def test_status_of_an_anthropic_only_organization_without_platform_key(
    db_session: AsyncSession,
) -> None:
    org, _ = await _seed_org(db_session)
    resolver = FakeResolver({"anthropic": "organization"})

    status = await service.embedding_status(db_session, organization_id=org.id, resolver=resolver)

    assert status.current.index == "platform" and status.current.provider == "openai"
    assert status.current.available is False and status.current.key_source is None
    assert status.notice == service.NOTICE_ADD_KEY
    assert status.message is not None and "Anthropic does not provide embeddings" in status.message
    by_provider = {option.provider: option for option in status.providers}
    assert by_provider["anthropic"].supports_embeddings is False
    assert by_provider["anthropic"].key_source == "organization"
    assert [m.model for m in by_provider["gemini"].models] == [GEMINI_MODEL]
    assert by_provider["openai"].reason == "no_credential"


async def test_status_of_an_anthropic_organization_using_the_platform_key(
    db_session: AsyncSession,
) -> None:
    org, _ = await _seed_org(db_session)
    resolver = FakeResolver({"anthropic": "organization", "openai": "platform"})

    status = await service.embedding_status(db_session, organization_id=org.id, resolver=resolver)

    assert status.current.available and status.current.key_source == "platform"
    assert status.notice == service.NOTICE_PLATFORM_KEY


async def test_status_without_notice_and_with_a_running_switch(
    db_session: AsyncSession, resolver: FakeResolver
) -> None:
    org, user = await _seed_org(db_session, indexed=2)
    row = await service.request_change(
        db_session,
        organization_id=org.id,
        provider="gemini",
        model=GEMINI_MODEL,
        actor_user_id=user.id,
    )
    assert row is not None

    status = await service.embedding_status(db_session, organization_id=org.id)

    assert status.notice is None and status.message is None
    assert status.building is not None
    assert (status.building.provider, status.building.model) == ("gemini", GEMINI_MODEL)
    assert (status.building.documents_total, status.building.documents_done) == (2, 0)
    assert status.current.index == "platform"  # the switch has not completed


async def test_status_of_an_organization_with_its_own_index(
    db_session: AsyncSession, resolver: FakeResolver
) -> None:
    org, _ = await _seed_org(db_session)
    db_session.add(
        OrgEmbeddingGeneration(
            organization_id=org.id,
            generation=1,
            embedding_provider="gemini",
            embedding_model=GEMINI_MODEL,
            vector_size=6,
            collection_name="c_org",
            state="active",
        )
    )
    await db_session.flush()

    status = await service.embedding_status(db_session, organization_id=org.id)

    assert status.current.index == "organization" and status.current.generation == 1
    assert status.current.key_source == "organization"


# --- change ----------------------------------------------------------------------------


async def test_change_rules(db_session: AsyncSession, resolver: FakeResolver) -> None:
    org, user = await _seed_org(db_session)
    kwargs = {"organization_id": org.id, "actor_user_id": user.id}

    # The platform identity is already current: nothing to build.
    assert (
        await service.request_change(
            db_session, provider="openai", model=settings.openai_embedding_model, **kwargs
        )
        is None
    )
    first = await service.request_change(
        db_session, provider="gemini", model=GEMINI_MODEL, **kwargs
    )
    again = await service.request_change(
        db_session, provider="gemini", model=GEMINI_MODEL, **kwargs
    )
    assert first is not None and again is first  # idempotent while building
    assert first.collection_name.endswith("_org_gemini_gemini_org_embed_d6")
    second = await service.request_change(
        db_session, provider="openai", model="big-embed", **kwargs
    )
    assert second is not None and second.generation == 2
    assert first.state == "failed" and first.error_code == "superseded"
    # Back to the current identity: the running switch is cancelled.
    assert (
        await service.request_change(
            db_session, provider="openai", model=settings.openai_embedding_model, **kwargs
        )
        is None
    )
    assert second.state == "failed"


async def test_change_needs_a_key_for_the_provider(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await _seed_org(db_session)
    monkeypatch.setattr(service, "_resolver", lambda: FakeResolver({"anthropic": "organization"}))

    with pytest.raises(OrgEmbeddingChangeError) as caught:
        await service.request_change(
            db_session,
            organization_id=org.id,
            provider="gemini",
            model=GEMINI_MODEL,
            actor_user_id=user.id,
        )
    assert (caught.value.code, caught.value.status_code) == (
        "embedding_provider_not_configured",
        409,
    )


async def test_application_maps_a_concurrent_switch_to_conflict(
    db_session: AsyncSession, resolver: FakeResolver, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import IntegrityError

    org, user = await _seed_org(db_session)

    async def _conflict(*_: Any, **__: Any) -> Any:
        raise IntegrityError("insert", {}, Exception("unique"))

    monkeypatch.setattr(service, "request_change", _conflict)
    with pytest.raises(OrgEmbeddingChangeError) as caught:
        await org_embedding.change_embedding(
            db_session,
            organization_id=org.id,
            actor_user_id=user.id,
            body=OrgEmbeddingChangeRequest(provider="gemini", model=GEMINI_MODEL),
        )
    assert (caught.value.code, caught.value.status_code) == ("change_in_progress", 409)


# --- HTTP --------------------------------------------------------------------------------


async def test_owner_switches_the_embedding_model(
    client: AsyncClient,
    db_session: AsyncSession,
    resolver: FakeResolver,
    published: list[Any],
) -> None:
    org, owner = await _seed_org(db_session, indexed=3)
    other_org, other_owner = await _seed_org(db_session)
    await db_session.commit()
    headers = _headers(owner, org, OrganizationRole.owner)

    response = await client.put(
        URL, json={"provider": "gemini", "model": GEMINI_MODEL}, headers=headers
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "building",
        "generation": 1,
        "provider": "gemini",
        "model": GEMINI_MODEL,
        "vector_size": 6,
    }
    rows = await _generations(db_session, org.id)
    assert [(r.state, r.documents_total) for r in rows] == [("building", 3)]
    assert len(published) == 1
    assert published[0].task_name == org_embedding.BUILD_TASK_NAME
    assert published[0].kwargs == {"organization_id": str(org.id), "generation_id": str(rows[0].id)}
    message = (
        await db_session.execute(
            select(OutboxMessage).where(OutboxMessage.organization_id == org.id)
        )
    ).scalar_one()
    assert message.queue == settings.celery_queue_documents_reindex
    assert "collection" not in response.text

    status = await client.get(URL, headers=headers)
    assert status.status_code == 200
    assert status.json()["building"]["documents_total"] == 3
    # Isolation: the other organization sees its own platform index and no switch.
    other = await client.get(URL, headers=_headers(other_owner, other_org, OrganizationRole.owner))
    assert other.status_code == 200
    assert other.json()["building"] is None and other.json()["current"]["index"] == "platform"
    assert await _generations(db_session, other_org.id) == []
    assert {call[0] for call in resolver.calls} == {org.id, other_org.id}


async def test_unchanged_choice_dispatches_nothing(
    client: AsyncClient, db_session: AsyncSession, resolver: FakeResolver, published: list[Any]
) -> None:
    org, owner = await _seed_org(db_session)
    await db_session.commit()

    response = await client.put(
        URL,
        json={"provider": "openai", "model": settings.openai_embedding_model},
        headers=_headers(owner, org, OrganizationRole.owner),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "unchanged" and response.json()["generation"] is None
    assert published == []


@pytest.mark.parametrize(
    ("body", "status_code", "detail"),
    [
        ({"provider": "anthropic", "model": "claude"}, 422, "embeddings_not_supported"),
        ({"provider": "gemini", "model": "nope"}, 422, "model_not_in_catalogue"),
        ({"provider": "openai", "model": "big-embed"}, 200, None),
    ],
)
async def test_validation_errors_are_safe_codes(
    client: AsyncClient,
    db_session: AsyncSession,
    resolver: FakeResolver,
    published: list[Any],
    body: dict[str, str],
    status_code: int,
    detail: str | None,
) -> None:
    org, owner = await _seed_org(db_session)
    await db_session.commit()

    response = await client.put(
        URL, json=body, headers=_headers(owner, org, OrganizationRole.owner)
    )

    assert response.status_code == status_code
    if detail is not None:
        assert response.json()["detail"] == detail


async def test_schema_validation_rejects_unknown_fields(
    client: AsyncClient, db_session: AsyncSession, resolver: FakeResolver
) -> None:
    org, owner = await _seed_org(db_session)
    await db_session.commit()

    response = await client.put(
        URL,
        json={"provider": "gemini", "model": GEMINI_MODEL, "collection_name": "other"},
        headers=_headers(owner, org, OrganizationRole.owner),
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    "role",
    [OrganizationRole.admin, OrganizationRole.member, OrganizationRole.viewer],
)
async def test_non_owners_are_refused(
    client: AsyncClient,
    db_session: AsyncSession,
    resolver: FakeResolver,
    published: list[Any],
    role: OrganizationRole,
) -> None:
    org, user = await _seed_org(db_session, role)
    await db_session.commit()
    headers = _headers(user, org, role)

    assert (await client.get(URL, headers=headers)).status_code == 403
    response = await client.put(
        URL, json={"provider": "gemini", "model": GEMINI_MODEL}, headers=headers
    )
    assert response.status_code == 403
    assert await _generations(db_session, org.id) == []
    assert published == []


async def test_not_found_while_organization_keys_are_off(
    client: AsyncClient,
    db_session: AsyncSession,
    resolver: FakeResolver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, owner = await _seed_org(db_session)
    await db_session.commit()
    headers = _headers(owner, org, OrganizationRole.owner)
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", False)

    assert (await client.get(URL, headers=headers)).status_code == 404
    response = await client.put(
        URL, json={"provider": "gemini", "model": GEMINI_MODEL}, headers=headers
    )
    assert response.status_code == 404


async def test_not_found_when_the_organization_flag_is_off(
    client: AsyncClient,
    db_session: AsyncSession,
    resolver: FakeResolver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.domains.admin.services.feature_flag_service import FeatureFlagService

    org, owner = await _seed_org(db_session)
    await db_session.commit()

    async def _off(*_: Any, **__: Any) -> bool:
        return False

    monkeypatch.setattr(FeatureFlagService, "is_enabled", _off)
    response = await client.get(URL, headers=_headers(owner, org, OrganizationRole.owner))
    assert response.status_code == 404


async def test_helpers_fall_back_safely(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from app.domains.ai.providers.credential_resolver import default_credential_resolver
    from app.interfaces.http import admin_vector_index

    assert admin_vector_index._user_id(SimpleNamespace(user_id="svc-account")) is None  # type: ignore[arg-type]
    monkeypatch.undo()
    assert service._resolver() is default_credential_resolver


async def test_platform_gemini_key_and_switch_from_an_own_index(
    db_session: AsyncSession, resolver: FakeResolver, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await _seed_org(db_session)
    resolver.sources["gemini"] = "platform"
    monkeypatch.setattr(settings, "gemini_api_key", None)
    assert not (await service.key_availability(org.id, "gemini", resolver=resolver)).available
    db_session.add(
        OrgEmbeddingGeneration(
            organization_id=org.id,
            generation=1,
            embedding_provider="openai",
            embedding_model="big-embed",
            vector_size=3072,
            collection_name="c_org_big",
            state="active",
        )
    )
    await db_session.flush()

    # The active own index is current; the platform model is a new generation.
    assert (
        await service.request_change(
            db_session,
            organization_id=org.id,
            provider="openai",
            model="big-embed",
            actor_user_id=user.id,
        )
        is None
    )
    row = await service.request_change(
        db_session,
        organization_id=org.id,
        provider="openai",
        model=settings.openai_embedding_model,
        actor_user_id=user.id,
    )
    assert row is not None and row.generation == 2
