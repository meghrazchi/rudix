"""Relational load of an import: tables in foreign-key order, then deferred keys (R17-07).

Each batch is one transaction on a session bound to the NEW organization, so every insert passes
the row-level security ``WITH CHECK``. After the commit the checkpoint records how many rows of
the table were read; on a retry the rows before the checkpoint are only replayed for deferred
foreign keys, the rest is inserted again idempotently.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import Table, bindparam, update

from app.domains.portability.archive import ArchiveMember
from app.domains.portability.services.apply.env import Run
from app.domains.portability.services.apply.fulltext import rebuild_fts
from app.domains.portability.services.apply.links import (
    keep_linked,
    links_for,
    missing_parents,
    norm_id,
)
from app.domains.portability.services.apply.scope import scope_filter
from app.domains.portability.services.apply.transform import Patch, Transformed
from app.domains.portability.services.apply.writer import insert_rows
from app.domains.portability.services.import_.rows import TableNormalizer

PATCH_BATCH = 500


def _last_key(table: Table, rows: list[dict[str, Any]]) -> str | None:
    if not rows:
        return None
    return "|".join(str(rows[-1].get(c.key)) for c in table.primary_key.columns)


def part_name(table: str) -> str:
    return f"table:{table}"


async def load_table(run: Run, member: ArchiveMember, norm: TableNormalizer) -> None:
    name = member.key
    part = run.state.part(part_name(name))
    if part.done and not run.deferred.get(name):
        return  # loaded completely before the crash and nothing to patch
    transformer = run.transformers[name]
    table = run.env.tables[name]
    seen = 0
    async for raw in run.walk.batches(member):
        rows = [norm.normalize(r) for r in raw]
        seen += len(rows)
        out: Transformed = transformer.transform(rows)
        run.patches.extend(out.patches)
        if part.done or seen <= part.raw:
            continue  # loaded before the crash: only the deferred keys were collected
        loaded = await keep_linked(run, name, out.rows, run.deferred.get(name, frozenset()))
        async with run.tenant_session() as session:
            await insert_rows(session, table, loaded)
            if name == "document_chunks":
                ids = [r["id"] for r in loaded]
                await rebuild_fts(session, table, ids)
            await session.commit()
        part.raw = seen
        part.kept += len(loaded)
        run.state.last_table = name
        run.state.last_key = _last_key(table, loaded)
        run.state.add("unmapped_users", out.unmapped_users)
        run.state.add("documents_unavailable", out.unavailable_files)
        await run.control.batch_done(run.state, rows=len(loaded))
    part.done = True
    part.raw = max(part.raw, seen)
    await run.control.batch_done(run.state)


async def apply_patches(run: Run) -> None:
    """Second pass: set the foreign keys that were inserted as NULL (cycles in the schema)."""
    grouped: dict[tuple[str, str], list[Patch]] = defaultdict(list)
    for patch in run.patches:
        grouped[(patch.table, patch.column)].append(patch)
    for (name, column), patches in sorted(grouped.items()):
        table = run.env.tables[name]
        pk = next(iter(table.primary_key.columns))
        stmt = update(table).where(pk == bindparam("b_pk")).values({column: bindparam("b_value")})
        # never touch a row of another organization
        stmt = stmt.where(scope_filter(table, run.new_org, run.env.tables))
        link = next(x for x in links_for(run.env.tables, name) if x.column == column)
        gone = await missing_parents(run, link, {p.value for p in patches})
        run.state.add("fk_skipped", sum(1 for p in patches if norm_id(p.value) in gone))
        patches = [p for p in patches if norm_id(p.value) not in gone]
        for start in range(0, len(patches), PATCH_BATCH):
            chunk: list[dict[str, Any]] = [
                {"b_pk": p.pk, "b_value": p.value} for p in patches[start : start + PATCH_BATCH]
            ]
            async with run.tenant_session() as session:
                await session.execute(stmt, chunk)
                await session.commit()
    run.patches.clear()
    run.state.steps_done.append("patches")
    await run.control.batch_done(run.state)
