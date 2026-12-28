"""Rollback of a failed import: remove the organization and everything it holds (R17-07).

There is no organization deletion service in the platform, so this module is the deletion
lifecycle of an imported organization. Order: stored files, vector points, graph nodes, then the
database rows in reverse load order (children before parents, cyclic keys set to NULL first),
the members that only existed for this organization, and finally the organization row. Every
step is idempotent, so a rollback that stopped halfway can simply be run again.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select, update

from app.clients import object_storage
from app.core.config import settings
from app.db.tenant_context import bind_session_tenant
from app.domains.portability.services.apply.env import ApplyEnv, table_order
from app.domains.portability.services.apply.scope import scope_clause
from app.domains.portability.services.apply.transform import SKIPPED_TABLES

KEY_BASES = ("uploads", "connectors", "sample")
GRAPH_DELETE = (
    "MATCH (n {organization_id: $org}) WITH n LIMIT 1000 DETACH DELETE n RETURN count(*) AS deleted"
)


async def _delete_prefix(env: ApplyEnv, prefix: str) -> int:
    client = env.storage_client
    deleted = 0
    token: str | None = None
    while True:
        kwargs: dict[str, Any] = {"Bucket": env.bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        listing = await asyncio.to_thread(client.list_objects_v2, **kwargs)
        for item in listing.get("Contents", []):
            await object_storage.delete_object(client, Bucket=env.bucket, Key=item["Key"])
            deleted += 1
        token = listing.get("NextContinuationToken") if listing.get("IsTruncated") else None
        if not token:
            return deleted


async def _only_here(env: ApplyEnv, org: UUID) -> list[UUID]:
    """Users created for this organization: home organization here, member nowhere else."""
    users = env.tables["users"]
    members = env.tables["organization_members"]
    elsewhere = (
        select(members.c.user_id)
        .where(members.c.user_id == users.c.id, members.c.organization_id != org)
        .exists()
    )
    async with env.session_factory() as session:
        bind_session_tenant(session, org)
        rows = await session.execute(
            select(users.c.id).where(users.c.organization_id == org, ~elsewhere)
        )
        return [r[0] for r in rows]


async def purge_storage(env: ApplyEnv, org: UUID, user_ids: list[UUID]) -> int:
    if env.storage_client is None:
        return 0
    prefixes = [f"{base}/{org}/" for base in KEY_BASES]
    prefixes += [f"avatars/{user}/" for user in user_ids]
    return sum([await _delete_prefix(env, prefix) for prefix in prefixes])


async def purge_vectors(env: ApplyEnv, org: UUID) -> int:
    lister = env.purge_collections or env.vector_collections
    if lister is None or env.delete_points is None:
        return 0
    collections = await lister(org)
    for collection in collections:
        await env.delete_points(collection, org)
    return len(collections)


async def purge_graph(env: ApplyEnv, org: UUID) -> int:
    if env.graph_driver is None:
        return 0
    total = 0
    while True:
        async with env.graph_driver.session(database=settings.neo4j_database) as session:
            result = await session.run(GRAPH_DELETE, {"org": str(org)})
            records = await result.data()
        deleted = int(records[0]["deleted"]) if records else 0
        total += deleted
        if not deleted:
            return total


async def purge_database(env: ApplyEnv, org: UUID, user_ids: list[UUID]) -> None:
    order, deferred = table_order(env.tables)
    async with env.session_factory() as session:
        bind_session_tenant(session, org)
        for name, column in deferred:
            table = env.tables[name]
            clause = scope_clause(table, org, env.tables)
            if clause is not None:
                await session.execute(update(table).where(clause).values({column: None}))
        for name in reversed(order):
            if name in SKIPPED_TABLES:
                continue
            table = env.tables[name]
            clause = scope_clause(table, org, env.tables)
            if clause is not None:
                await session.execute(delete(table).where(clause))
        users = env.tables["users"]
        if user_ids:
            await session.execute(delete(users).where(users.c.id.in_(user_ids)))
        organizations = env.tables["organizations"]
        await session.execute(delete(organizations).where(organizations.c.id == org))
        await session.commit()


async def purge_organization(env: ApplyEnv, org: UUID) -> dict[str, int]:
    """Remove the organization and all its data from every store."""
    user_ids = await _only_here(env, org)
    removed = {
        "objects": await purge_storage(env, org, user_ids),
        "collections": await purge_vectors(env, org),
        "graph_nodes": await purge_graph(env, org),
    }
    await purge_database(env, org, user_ids)
    return removed
