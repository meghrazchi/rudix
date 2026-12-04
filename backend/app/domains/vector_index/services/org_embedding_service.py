"""The organization's embedding provider and model (1.1.0, R11-08).

``embedding_status`` tells the owner which provider and model embed the organization's
documents, which key is used (the organization's own or the platform key), the progress of
a running switch, and what to do when no key can embed. Anthropic has no embeddings: an
organization whose only key is Anthropic uses the platform embedding key when that is
allowed, or must add an OpenAI or Gemini key.

``request_change`` validates a new provider and model against the catalogues
(``OPENAI_EMBEDDING_MODELS``, ``GEMINI_EMBEDDING_MODELS``) and the organization's keys, and
creates a ``building`` generation. A running build of another identity becomes ``failed``
(``superseded``) and its points are purged after ``ORG_EMBEDDING_RETIRE_GRACE_SECONDS``. The
caller enqueues the re-embed job and the purge in the same transaction
(``app.application.admin.org_embedding``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.settings.gemini import gemini_embedding_dimensions
from app.core.settings.model_credentials import openai_embedding_dimensions
from app.domains.ai.providers.context import CredentialSource, ProviderContext
from app.domains.ai.providers.errors import ProviderError
from app.domains.vector_index.repositories import org_generations as repo
from app.domains.vector_index.schemas.org_embedding import (
    OrgEmbeddingBuilding,
    OrgEmbeddingCurrent,
    OrgEmbeddingModelOption,
    OrgEmbeddingProviderOption,
    OrgEmbeddingStatusResponse,
)
from app.domains.vector_index.services import generation_service, org_index_service
from app.models.org_embedding_generation import OrgEmbeddingGeneration

CHOOSABLE_PROVIDERS = ("openai", "gemini")
STATUS_PROVIDERS = ("openai", "anthropic", "gemini")
NO_EMBEDDING_PROVIDERS = ("anthropic",)

NOTICE_ADD_KEY = "add_embedding_key"
NOTICE_PLATFORM_KEY = "platform_embedding_key"
_MESSAGES = {
    NOTICE_ADD_KEY: (
        "No key can embed this organization's documents. Anthropic does not provide "
        "embeddings: add an OpenAI or Gemini key, or allow the platform key."
    ),
    NOTICE_PLATFORM_KEY: (
        "Anthropic does not provide embeddings. Documents are embedded with the platform "
        "key; add an OpenAI or Gemini key to use your own."
    ),
}


class OrgEmbeddingChangeError(Exception):
    """A change that cannot be made; ``code`` is safe to return."""

    def __init__(self, code: str, status_code: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class Identity:
    provider: str
    model: str
    vector_size: int


@dataclass(frozen=True)
class KeyAvailability:
    available: bool
    source: str | None = None
    reason: str | None = None


def catalogue() -> dict[str, dict[str, int]]:
    """``{provider: {model: vector size}}`` an organization may choose from."""
    return {
        "openai": openai_embedding_dimensions(settings.openai_embedding_models),
        "gemini": gemini_embedding_dimensions(settings.gemini_embedding_models),
    }


async def platform_identity() -> Identity:
    snapshot = await generation_service.registry.snapshot()
    target = snapshot.active or generation_service.legacy_target()
    return Identity(
        provider=settings.embedding_default_provider.strip().lower(),
        model=target.embedding_model,
        vector_size=int(target.vector_size),
    )


def _resolver() -> Any:
    from app.domains.ai.providers.credential_resolver import default_credential_resolver

    return default_credential_resolver


async def key_availability(
    organization_id: UUID, provider: str, *, resolver: Any = None
) -> KeyAvailability:
    """Which key a call for ``provider`` would use, or why none can be used."""
    ctx = ProviderContext(organization_id=organization_id, task_type="embedding")
    try:
        route = await (resolver or _resolver()).resolve(ctx, provider)
    except ProviderError as exc:
        reason = getattr(exc, "reason", None) or "provider_not_allowed"
        return KeyAvailability(available=False, reason=str(reason))
    source = route.credential.source
    if source is CredentialSource.platform and not _platform_key_configured(provider):
        return KeyAvailability(available=False, reason="no_credential")
    return KeyAvailability(available=True, source=source.value)


def _platform_key_configured(provider: str) -> bool:
    if provider == "openai":
        return settings.openai_api_key is not None
    if provider == "gemini":
        return settings.gemini_api_key is not None
    if provider == "anthropic":
        return settings.anthropic_api_key is not None
    return True


def _options(
    availability: dict[str, KeyAvailability], models: dict[str, dict[str, int]]
) -> list[OrgEmbeddingProviderOption]:
    options = []
    for provider in STATUS_PROVIDERS:
        key = availability[provider]
        options.append(
            OrgEmbeddingProviderOption(
                provider=provider,
                supports_embeddings=provider not in NO_EMBEDDING_PROVIDERS,
                available=key.available,
                key_source=key.source,  # type: ignore[arg-type]
                reason=key.reason,
                models=[
                    OrgEmbeddingModelOption(model=name, vector_size=size)
                    for name, size in sorted(models.get(provider, {}).items())
                ],
            )
        )
    return options


def _notice(current: KeyAvailability, anthropic: KeyAvailability) -> str | None:
    if not current.available:
        return NOTICE_ADD_KEY
    if anthropic.source == CredentialSource.organization.value and current.source == (
        CredentialSource.platform.value
    ):
        return NOTICE_PLATFORM_KEY
    return None


async def embedding_status(
    session: AsyncSession, *, organization_id: UUID, resolver: Any = None
) -> OrgEmbeddingStatusResponse:
    rows = await repo.list_for_org(session, organization_id=organization_id)
    active = next((r for r in rows if r.state == "active"), None)
    building = next((r for r in rows if r.state == "building"), None)
    if active is not None:
        identity = Identity(active.embedding_provider, active.embedding_model, active.vector_size)
    else:
        identity = await platform_identity()
    availability = {
        provider: await key_availability(organization_id, provider, resolver=resolver)
        for provider in STATUS_PROVIDERS
    }
    current_key = availability.get(identity.provider) or await key_availability(
        organization_id, identity.provider, resolver=resolver
    )
    notice = _notice(current_key, availability["anthropic"])
    return OrgEmbeddingStatusResponse(
        current=OrgEmbeddingCurrent(
            index="organization" if active is not None else "platform",
            provider=identity.provider,
            model=identity.model,
            vector_size=identity.vector_size,
            generation=active.generation if active is not None else None,
            activated_at=active.activated_at if active is not None else None,
            key_source=current_key.source,  # type: ignore[arg-type]
            available=current_key.available,
        ),
        building=await _building(session, organization_id, building),
        providers=_options(availability, catalogue()),
        notice=notice,
        message=_MESSAGES.get(notice) if notice else None,
    )


async def _building(
    session: AsyncSession, organization_id: UUID, row: OrgEmbeddingGeneration | None
) -> OrgEmbeddingBuilding | None:
    if row is None:
        return None
    total = await repo.count_indexed_documents(session, organization_id=organization_id)
    done = await repo.count_done(session, organization_id=organization_id, generation_id=row.id)
    return OrgEmbeddingBuilding(
        generation=row.generation,
        provider=row.embedding_provider,
        model=row.embedding_model,
        vector_size=row.vector_size,
        documents_total=total,
        documents_done=min(done, total),
        started_at=row.created_at,
    )


def validate_choice(provider: str, model: str) -> Identity:
    key = provider.strip().lower()
    if key in NO_EMBEDDING_PROVIDERS:
        raise OrgEmbeddingChangeError("embeddings_not_supported")
    if key not in CHOOSABLE_PROVIDERS:
        raise OrgEmbeddingChangeError("provider_not_supported")
    size = catalogue()[key].get(model.strip())
    if size is None:
        raise OrgEmbeddingChangeError("model_not_in_catalogue")
    return Identity(provider=key, model=model.strip(), vector_size=size)


async def awaiting_purge(
    session: AsyncSession, *, organization_id: UUID
) -> list[OrgEmbeddingGeneration]:
    """Failed builds whose points are not purged yet (each needs a purge scheduled)."""
    rows = await repo.list_for_org(session, organization_id=organization_id)
    return [row for row in rows if row.state == "failed"]


async def request_change(
    session: AsyncSession,
    *,
    organization_id: UUID,
    provider: str,
    model: str,
    actor_user_id: UUID | None,
    resolver: Any = None,
) -> OrgEmbeddingGeneration | None:
    """Create the building generation for a new identity; None when it is already the
    organization's index. A running switch to another identity is superseded."""
    wanted = validate_choice(provider, model)
    key = await key_availability(organization_id, wanted.provider, resolver=resolver)
    if not key.available:
        raise OrgEmbeddingChangeError("embedding_provider_not_configured", status_code=409)
    rows = await repo.list_for_org(session, organization_id=organization_id)
    active = next((r for r in rows if r.state == "active"), None)
    building = next((r for r in rows if r.state == "building"), None)
    if active is not None:
        current = Identity(active.embedding_provider, active.embedding_model, active.vector_size)
    else:
        current = await platform_identity()
    if building is not None:
        same = Identity(building.embedding_provider, building.embedding_model, building.vector_size)
        if same == wanted:
            return building
        # Its partial points are purged after the grace period (a page of the superseded
        # build may still be in flight); the caller schedules ``vector_index.org_purge``.
        grace = timedelta(seconds=settings.org_embedding_retire_grace_seconds)
        building.state, building.error_code = "failed", "superseded"
        building.retire_after = datetime.now(UTC) + grace
        await session.flush()
    if current == wanted:
        return None
    row = await repo.create(
        session,
        organization_id=organization_id,
        generation=max((r.generation for r in rows), default=0) + 1,
        embedding_provider=wanted.provider,
        embedding_model=wanted.model,
        vector_size=wanted.vector_size,
        collection_name=org_index_service.collection_name(
            wanted.provider, wanted.model, wanted.vector_size
        ),
        requested_by_id=actor_user_id,
        documents_total=await repo.count_indexed_documents(
            session, organization_id=organization_id
        ),
    )
    return row
