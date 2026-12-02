"""Which index and embedding provider a query uses (R06-08, R11-08).

``QueryRetrievalService`` asks here for the tenant's own active generation (organization
embedding keys, R11-08) before it falls back to the platform generation registry (R06-08).
Explicit constructor values on the service win over both.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.core.config import settings
from app.db.tenant_context import get_current_tenant_id
from app.domains.ai.providers.protocols import EmbeddingProvider
from app.domains.vector_index.services import org_index_service
from app.domains.vector_index.services.generation_service import (
    GenerationTarget,
    configured_alias,
    read_target_for_vector,
    registry,
)


def org_read_target(explicit_collection: str | None) -> GenerationTarget | None:
    """The active generation of the tenant's own index, or None (platform index or an
    explicit collection)."""
    if explicit_collection is not None:
        return None
    return org_index_service.current_read_target()


async def refresh() -> None:
    """Load the platform registry (TTL cache) and, with organization keys on, the tenant's
    own index state, before model or collection are read."""
    if configured_alias() is not None:
        await registry.snapshot()
    tenant = get_current_tenant_id()
    if tenant is not None:
        await org_index_service.org_state(tenant)


def search_collection(query_vector: Sequence[float]) -> str:
    """The tenant's own collection for a vector of its active (or a retired) generation's
    size, else the platform collection whose dimension the vector has."""
    state = org_index_service.current_state()
    if state is not None and state.active is not None:
        own = state.target_for_vector(len(query_vector))
        if own is not None:
            return own.collection_name
    return read_target_for_vector(len(query_vector))[0]


def own_provider(own: GenerationTarget | None) -> EmbeddingProvider | None:
    """The provider of the tenant's own generation when it is not the platform embedding
    provider, else None (the usual resolution applies)."""
    default_key = settings.embedding_default_provider.strip().lower()
    if own is None or own.embedding_provider in (None, default_key):
        return None
    provider: EmbeddingProvider = org_index_service.provider_for(own.embedding_provider)
    return provider
