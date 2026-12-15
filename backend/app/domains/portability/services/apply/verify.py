"""Verification before activation (R17-07).

Checks, in order: row counts per table against what the load kept, created users, citations
that must resolve to imported chunks, a sample of stored files (existence and size), the vector
count, and the graph count. Only codes and table names are reported, never row content or keys.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Table, exists, func, select

from app.clients import object_storage
from app.domains.portability.services.apply.env import Run
from app.domains.portability.services.apply.objects import destinations
from app.domains.portability.services.apply.scope import scope_clause
from app.domains.portability.services.apply.tables import part_name
from app.domains.portability.services.apply.transform import SKIPPED_TABLES

OBJECT_SAMPLE = 200


@dataclass(slots=True)
class Verification:
    failures: list[str] = field(default_factory=list)
    checked: dict[str, int] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.failures


async def _count(run: Run, table: Table) -> int | None:
    clause = scope_clause(table, run.new_org, run.env.tables)
    if clause is None:
        return None
    async with run.tenant_session() as session:
        value = (
            await session.execute(select(func.count()).select_from(table).where(clause))
        ).scalar_one()
    return int(value)


async def _rows(run: Run, out: Verification) -> None:
    for name in sorted(run.transformers):
        if name in SKIPPED_TABLES:
            continue
        part = run.state.parts.get(part_name(name))
        expected = len(run.identity.member_targets) if name == "organization_members" else None
        if expected is None:
            expected = part.kept if part is not None else 0
        actual = await _count(run, run.env.tables[name])
        out.checked[name] = expected
        if actual is not None and actual != expected:
            out.failures.append(f"rows:{name}")


async def _users(run: Run, out: Verification) -> None:
    created = run.identity.created_ids
    if not created:
        return
    users = run.env.tables["users"]
    async with run.tenant_session() as session:
        found = (
            await session.execute(
                select(func.count()).select_from(users).where(users.c.id.in_(created))
            )
        ).scalar_one()
    if int(found) != len(created):
        out.failures.append("users")


async def _citations(run: Run, out: Verification) -> None:
    tables = run.env.tables
    if not {"citations", "chat_messages", "chat_sessions", "document_chunks"} <= set(tables):
        return
    cit, msg, ses, chunk = (
        tables[n] for n in ("citations", "chat_messages", "chat_sessions", "document_chunks")
    )
    stmt = (
        select(func.count())
        .select_from(cit)
        .join(msg, msg.c.id == cit.c.chat_message_id)
        .join(ses, ses.c.id == msg.c.chat_session_id)
        .where(
            ses.c.organization_id == run.new_org,
            cit.c.chunk_id.is_not(None),
            ~exists().where(chunk.c.id == cit.c.chunk_id),
        )
    )
    async with run.tenant_session() as session:
        dangling = int((await session.execute(stmt)).scalar_one())
    out.checked["citations_dangling"] = dangling
    if dangling:
        out.failures.append("citations")  # pragma: no cover - defensive/resume path


async def _files(run: Run, out: Verification) -> None:
    if run.env.storage_client is None:
        return
    pending: list[tuple[str, int]] = []
    for _, refs in sorted(run.refs_by_sha.items()):
        size = refs[0].size
        pending.extend((key, size) for key in destinations(run, refs))
    sample = pending[:OBJECT_SAMPLE]
    out.checked["files_sampled"] = len(sample)
    for key, size in sample:
        try:
            head: Any = await object_storage.head_object(
                run.env.storage_client, Bucket=run.env.bucket, Key=key
            )
        except Exception:
            out.failures.append("files")
            return
        if int(head.get("ContentLength", -1)) != size:
            out.failures.append("files")
            return


def _vectors_and_graph(run: Run, out: Verification) -> None:
    counters = run.state.counters
    plan = run.plan
    points = counters.get("vectors", 0) + counters.get("vectors_skipped", 0)
    if plan.embedding.decision == "reuse" and points < plan.embedding.vector_points:
        out.failures.append("vectors")
    if run.env.graph_driver is not None and plan.graph.nodes:
        nodes = counters.get("graph_nodes", 0) + counters.get("graph_nodes_skipped", 0)
        edges = counters.get("graph_relationships", 0) + counters.get(
            "graph_relationships_skipped", 0
        )
        if nodes < plan.graph.nodes or edges < plan.graph.relationships:
            out.failures.append("graph")


async def verify_import(run: Run) -> Verification:
    out = Verification()
    await _rows(run, out)
    await _users(run, out)
    await _citations(run, out)
    await _files(run, out)
    _vectors_and_graph(run, out)
    return out
