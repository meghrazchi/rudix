"""One pass over the archive that loads everything, in stream order (R17-07).

The writer put the parts in this order, which is also the order the load needs: tables in
foreign-key order, then stored files, vectors, and the graph. Deferred foreign keys are patched
as soon as the last table is in, before the first file is stored.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import Table

from app.domains.portability.registry import get_entry
from app.domains.portability.services.apply import graph, vectors
from app.domains.portability.services.apply.env import ApplyEnv, Run, table_order
from app.domains.portability.services.apply.identity import IdentityResult
from app.domains.portability.services.apply.ids import IdMapper
from app.domains.portability.services.apply.objects import store_object
from app.domains.portability.services.apply.stream import normalizer_for
from app.domains.portability.services.apply.tables import apply_patches, load_table
from app.domains.portability.services.apply.transform import (
    SKIPPED_TABLES,
    TableTransformer,
    TransformContext,
)


def known_values() -> tuple[frozenset[str], frozenset[str]]:
    from app.domains.admin.services.feature_flag_service import _SETTINGS_ATTR
    from app.models.permissions import PermissionType

    return frozenset(p.value for p in PermissionType), frozenset(_SETTINGS_ATTR)


def make_context(
    env: ApplyEnv, new_org: UUID, mode: str, identity: IdentityResult
) -> tuple[TransformContext, IdMapper]:
    order, _ = table_order(env.tables)
    permissions, flags = known_values()
    ids = IdMapper(mode, new_org, identity.user_map)
    ctx = TransformContext(
        new_org=new_org,
        ids=ids,
        fallback_user=identity.fallback_user or new_org,
        bucket=env.bucket,
        remapped_tables=frozenset(order) - SKIPPED_TABLES,
        dropped_users=frozenset(identity.dropped_users),
        known_permissions=permissions,
        known_flags=flags,
    )
    return ctx, ids


def make_transformers(
    tables: Mapping[str, Table], ctx: TransformContext
) -> tuple[dict[str, TableTransformer], dict[str, frozenset[str]]]:
    order, deferred_pairs = table_order(tables)
    deferred: dict[str, frozenset[str]] = {}
    for name, column in deferred_pairs:
        deferred[name] = deferred.get(name, frozenset()) | {column}
    transformers = {
        name: TableTransformer(tables[name], get_entry(name), ctx, deferred.get(name, frozenset()))
        for name in order
        if name not in SKIPPED_TABLES
    }
    return transformers, deferred


async def _finish_tables(run: Run) -> None:
    if "patches" in run.state.steps_done:
        run.patches.clear()
    else:
        await apply_patches(run)


async def load_archive(run: Run) -> None:
    plan = run.plan
    reuse = plan.embedding.decision == "reuse"
    tables_closed = False
    try:
        while (member := await run.walk.next_member()) is not None:
            if member.kind == "table":
                if member.key in run.transformers:
                    norm = normalizer_for(member, run.reader, run.env.tables, run.env.schema.chain)
                    if norm is not None:
                        await load_table(run, member, norm)
                continue
            if not tables_closed:
                await _finish_tables(run)
                tables_closed = True
            if member.kind == "object":
                await store_object(run, member)
            elif member.kind == "vectors" and reuse:
                await vectors.load_vectors(run, member)
            elif member.kind == "graph_nodes" and run.env.graph_driver is not None:
                await graph.load_nodes(run, member)
            elif member.kind == "graph_relationships" and run.env.graph_driver is not None:
                await graph.load_relationships(run, member)
        if not tables_closed:
            await _finish_tables(run)
    finally:
        await run.walk.close()


def describe(run: Run) -> dict[str, Any]:
    return {k: v.kept for k, v in run.state.parts.items() if k.startswith("table:")}
