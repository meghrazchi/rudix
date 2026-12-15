"""Collaborators and per-run context of the apply step (R17-07).

Every client is injected: the job passes the real ones (``default_env`` in the application
module), tests pass doubles. ``Run`` carries what every stage of one apply needs.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import Table
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tenant_context import bind_session_tenant
from app.domains.portability.archive import ArchiveLimits, ArchiveReader
from app.domains.portability.registry import fk_edges, load_order
from app.domains.portability.services.apply.identity import IdentityResult
from app.domains.portability.services.apply.ids import IdMapper
from app.domains.portability.services.apply.progress import ApplyState, Control
from app.domains.portability.services.apply.stream import ObjectRefRow, Prepared, Walk
from app.domains.portability.services.apply.transform import Patch, TableTransformer
from app.domains.portability.services.import_.compat import TargetSchema
from app.domains.portability.services.import_.schemas import ImportPlan


@dataclass(slots=True)
class ApplyEnv:
    session_factory: Callable[[], AsyncSession]
    read_factory: Callable[[], AbstractAsyncContextManager[AsyncSession]]
    storage_client: Any
    limits: ArchiveLimits
    schema: TargetSchema
    tables: Mapping[str, Table]
    bucket: str
    upsert_points: Callable[[str, list[Any]], Awaitable[None]] | None = None
    vector_collections: Callable[[UUID], Awaitable[list[str]]] | None = None
    purge_collections: Callable[[UUID], Awaitable[list[str]]] | None = None
    delete_points: Callable[[str, UUID], Awaitable[None]] | None = None
    graph_driver: Any | None = None
    enqueue: Callable[..., Awaitable[Any]] | None = None
    email_service: Any | None = None
    bypass_check: Callable[[], bool] | None = None


def table_order(tables: Mapping[str, Table]) -> tuple[list[str], list[tuple[str, str]]]:
    """Load order and deferred foreign keys of the exported tables (from the registry)."""
    return load_order(fk_edges(tables.values()))


@dataclass(slots=True)
class Run:
    env: ApplyEnv
    plan: ImportPlan
    state: ApplyState
    control: Control
    reader: ArchiveReader
    walk: Walk
    new_org: UUID
    acting_org: UUID
    job_id: UUID
    ids: IdMapper
    identity: IdentityResult
    prepared: Prepared
    transformers: dict[str, TableTransformer]
    deferred: dict[str, frozenset[str]]
    refs_by_sha: dict[str, list[ObjectRefRow]] = field(default_factory=dict)
    seen: dict[str, int] = field(default_factory=dict)
    patches: list[Patch] = field(default_factory=list)
    graph_keys: dict[str, tuple[str, str, Any]] = field(default_factory=dict)

    def tenant_session(self) -> AsyncSession:
        session = self.env.session_factory()
        bind_session_tenant(session, self.new_org)
        return session
