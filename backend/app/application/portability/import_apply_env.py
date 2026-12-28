"""The real clients of the apply job (R17-07): database, storage, vectors, graph, queue."""

from __future__ import annotations

import inspect
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.db.base import Base
from app.domains.portability.archive import ArchiveLimits
from app.domains.portability.services.apply.env import ApplyEnv
from app.domains.portability.services.import_.compat import load_target_schema


async def _upsert(collection: str, points: list[Any]) -> None:
    from app.clients import qdrant_client as qdrant_module

    client = qdrant_module.injected_sync_client() or qdrant_module.get_async_write_client()
    result = client.upsert(collection_name=collection, points=points, wait=True)
    if inspect.isawaitable(result):
        await result


async def _write_collections(org: UUID) -> list[str]:
    from app.domains.vector_index.services import generation_service, org_index_service

    targets = await org_index_service.write_targets(org)
    if targets is None:
        targets = await generation_service.resolve_write_targets()
    return [t.collection_name for t in targets]


async def _purge_collections(org: UUID) -> list[str]:
    from app.domains.vector_index.services import generation_service, org_index_service

    own = await org_index_service.delete_collections(org)
    return list(dict.fromkeys([*await generation_service.resolve_delete_collections(), *own]))


async def _delete_points(collection: str, org: UUID) -> None:
    from app.domains.documents.services.qdrant_service import QdrantService

    await QdrantService().delete_organization_points(
        collection_name=collection, organization_id=org
    )


def default_env() -> ApplyEnv:
    from app.clients.object_storage_client import get_object_storage_client
    from app.db.session import SessionLocal, maintenance_session
    from app.domains.portability.services.export.graph import graph_driver
    from app.workers.dispatch import enqueue

    return ApplyEnv(
        session_factory=SessionLocal,
        read_factory=maintenance_session,
        storage_client=get_object_storage_client(),
        limits=ArchiveLimits.from_settings(settings),
        schema=load_target_schema(),
        tables=Base.metadata.tables,
        bucket=settings.object_storage_bucket,
        upsert_points=_upsert,
        vector_collections=_write_collections,
        purge_collections=_purge_collections,
        delete_points=_delete_points,
        graph_driver=graph_driver(),
        enqueue=enqueue,
    )
