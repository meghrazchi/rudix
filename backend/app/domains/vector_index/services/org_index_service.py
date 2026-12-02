"""Which index an organization reads and writes (1.1.0, R11-08).

The index identity is the embedding provider, model, and vector size. Organizations without
their own generation use the platform index (``generation_service``) exactly as before. An
organization that chose its own embedding provider or model has:

- an ``active`` generation: queries embed with its provider and model and search its
  collection; ingestion writes there;
- while a switch runs, a ``building`` generation that the re-embed job fills
  (``org_reindex_service``). Queries keep using the active generation (or the platform
  index) until the new one is complete, so query-time embedding always uses the model of
  the generation it searches, never the newly chosen one;
- ``retired`` generations, still readable for ``ORG_EMBEDDING_RETIRE_GRACE_SECONDS`` after a
  switch (a process may still hold the old target), then purged;
- ``failed`` generations (a build superseded by another switch, or stopped by a permanent
  error): never read, but their collection may hold some of the organization's points, so
  document deletes still reach it until they are purged after the same grace period.

Collections are shared by every organization with the same identity
(``{QDRANT_COLLECTION}_org_{provider}_{model}_d{size}``); every read, write, and delete
filters on ``organization_id``, as in the platform collection.

The state is read in a session bound to the organization and cached per process for
``VECTOR_INDEX_REGISTRY_CACHE_SECONDS``. With ``FEATURE_ENABLE_ORG_MODEL_CREDENTIALS`` off
every organization reads and writes the platform index; document deletes still read the
organization's generation rows so they reach the points written while the switch was on.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.core.logging import get_logger
from app.db.tenant_context import get_current_tenant_id, tenant_context_scope
from app.domains.vector_index.repositories import org_generations as repo
from app.domains.vector_index.services.generation_service import GenerationTarget, model_slug
from app.models.org_embedding_generation import OrgEmbeddingGeneration

logger = get_logger("vector_index.org")

_CACHE_MAX_ENTRIES = 10_000


@dataclass(frozen=True)
class OrgIndexState:
    organization_id: UUID
    active: GenerationTarget | None = None
    building: GenerationTarget | None = None
    # Retired generations whose points are not purged yet, newest first.
    retired: tuple[GenerationTarget, ...] = ()
    # Failed builds whose points are not purged yet (never read, only deleted from).
    failed: tuple[GenerationTarget, ...] = ()

    @property
    def delete_collections(self) -> list[str]:
        """Every organization collection that may hold the organization's points."""
        targets = [*([self.active] if self.active else []), *self.retired]
        if self.building is not None:
            targets.append(self.building)
        targets.extend(self.failed)
        return list(dict.fromkeys(t.collection_name for t in targets))

    def target_for_vector(self, dimension: int) -> GenerationTarget | None:
        """The active generation when the vector has its size, else the newest retired one
        with that size (a query embedded just before the switch); None otherwise."""
        if self.active is None:
            return None
        if self.active.vector_size == dimension:
            return self.active
        return next((t for t in self.retired if t.vector_size == dimension), None)


def enabled() -> bool:
    return bool(settings.feature_enable_org_model_credentials)


def collection_name(provider: str, model: str, vector_size: int) -> str:
    """The shared collection of one index identity."""
    return (
        f"{settings.qdrant_collection}_org_{model_slug(provider)}_{model_slug(model)}"
        f"_d{int(vector_size)}"
    )


def to_target(row: OrgEmbeddingGeneration) -> GenerationTarget:
    return GenerationTarget(
        collection_name=row.collection_name,
        embedding_model=row.embedding_model,
        vector_size=int(row.vector_size),
        generation=int(row.generation),
        generation_id=row.id,
        state=row.state,
        embedding_provider=row.embedding_provider,
        organization_id=row.organization_id,
    )


def build_state(organization_id: UUID, rows: list[OrgEmbeddingGeneration]) -> OrgIndexState:
    def newest(state: str) -> OrgEmbeddingGeneration | None:
        matching = [row for row in rows if row.state == state]
        return max(matching, key=lambda row: row.generation) if matching else None

    active, building = newest("active"), newest("building")

    def by_state(state: str) -> list[OrgEmbeddingGeneration]:
        return sorted(
            (row for row in rows if row.state == state),
            key=lambda row: row.generation,
            reverse=True,
        )

    retired, failed = by_state("retired"), by_state("failed")
    return OrgIndexState(
        organization_id=organization_id,
        active=to_target(active) if active is not None else None,
        building=to_target(building) if building is not None else None,
        retired=tuple(to_target(row) for row in retired),
        failed=tuple(to_target(row) for row in failed),
    )


def provider_for(provider_key: str) -> Any:
    """The embedding provider for ``provider_key`` (organization key routing applies)."""
    from app.domains.ai.providers.factory import default_provider_factory

    return default_provider_factory.get_embedding_provider(provider_key)


class OrgIndexRegistry:
    """Per-process TTL cache of organizations' index state."""

    def __init__(self) -> None:
        self._entries: dict[UUID, tuple[float, OrgIndexState]] = {}

    def invalidate(self, organization_id: UUID | None = None) -> None:
        if organization_id is None:
            self._entries.clear()
        else:
            self._entries.pop(organization_id, None)

    def cached(self, organization_id: UUID) -> OrgIndexState | None:
        """The last loaded state (sync callers); None before the first load or when off."""
        if not enabled():
            return None
        entry = self._entries.get(organization_id)
        return entry[1] if entry is not None else None

    async def state(
        self, organization_id: UUID, *, force: bool = False, ignore_flag: bool = False
    ) -> OrgIndexState | None:
        if not enabled() and not ignore_flag:
            return None
        entry = self._entries.get(organization_id)
        ttl = settings.vector_index_registry_cache_seconds
        if entry is not None and not force and time.monotonic() - entry[0] < ttl:
            return entry[1]
        try:
            rows = await self._load(organization_id)
        except Exception as exc:
            if entry is None:
                raise
            logger.warning(
                "vector_index.org.refresh_failed",
                organization_id=str(organization_id),
                error_type=type(exc).__name__,
            )
            return entry[1]
        state = build_state(organization_id, rows)
        if len(self._entries) >= _CACHE_MAX_ENTRIES:
            self._entries.clear()
        self._entries[organization_id] = (time.monotonic(), state)
        return state

    @staticmethod
    async def _load(organization_id: UUID) -> list[OrgEmbeddingGeneration]:
        from app.db import session as db_session_module

        with tenant_context_scope(organization_id):
            async with db_session_module.SessionLocal() as session:
                session.info["organization_id"] = organization_id
                rows = await repo.list_for_org(session, organization_id=organization_id)
                session.expunge_all()
        return rows


registry = OrgIndexRegistry()


async def org_state(organization_id: UUID | None) -> OrgIndexState | None:
    if organization_id is None:
        return None
    return await registry.state(organization_id)


def current_state() -> OrgIndexState | None:
    """The cached state of the organization in the tenant context, if it has its own index
    or a build running."""
    tenant = get_current_tenant_id()
    return registry.cached(tenant) if tenant is not None else None


def current_read_target() -> GenerationTarget | None:
    """The active organization generation of the tenant, or None (platform index)."""
    state = current_state()
    return state.active if state is not None else None


async def write_targets(organization_id: UUID) -> list[GenerationTarget] | None:
    """``[active]`` for an organization with its own index, else None (platform targets).

    A building generation is not written by ingestion: the re-embed job picks up every
    indexed document it does not hold yet, including documents ingested during the build.
    """
    state = await org_state(organization_id)
    if state is None or state.active is None:
        return None
    return [state.active]


async def delete_collections(organization_id: UUID) -> list[str]:
    """Every organization collection that may hold the organization's points.

    Read whatever the flag state: an organization that switched while
    ``FEATURE_ENABLE_ORG_MODEL_CREDENTIALS`` was on keeps points in its collections after the
    switch is turned off, and deleted documents must leave them too (F143). With the flag off
    a failed read is logged and the platform delete goes ahead.
    """
    if enabled():
        state = await org_state(organization_id)
    else:
        try:
            state = await registry.state(organization_id, ignore_flag=True)
        except Exception as exc:
            logger.warning(
                "vector_index.org.delete_state_failed",
                organization_id=str(organization_id),
                error_type=type(exc).__name__,
            )
            return []
    return state.delete_collections if state is not None else []
