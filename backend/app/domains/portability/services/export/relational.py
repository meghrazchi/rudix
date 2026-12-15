"""Write every exported table of one organization into the archive (R17-04).

Tables are written in registry load order (parents first). All reads come from the one
snapshot session; the archive writer runs in a worker thread and pulls batches through the
loop bridge, so memory stays bounded by the batch size. Cancellation is checked after every
batch (``ProgressTracker.batch``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import Table

from app.domains.portability.archive import ArchiveWriter
from app.domains.portability.archive.manifest import ReportExclusion
from app.domains.portability.registry import (
    Policy,
    fk_edges,
    get_entry,
    iter_entries,
    load_order,
)
from app.domains.portability.services.export.bridge import LoopBridge
from app.domains.portability.services.export.columns import ColumnPlan, build_plan
from app.domains.portability.services.export.options import ExportOptions
from app.domains.portability.services.export.progress import ProgressTracker
from app.domains.portability.services.export.selection import iter_batches, scope_predicate
from app.domains.portability.services.export.snapshot import Snapshot

RowTap = Callable[[Mapping[str, Any]], None]
DEFAULT_BATCH_SIZE = 1000


@dataclass(slots=True)
class RelationalResult:
    counts: dict[str, int] = field(default_factory=dict)
    exclusions: list[ReportExclusion] = field(default_factory=list)


def export_order(tables: Mapping[str, Table]) -> list[str]:
    """Exported tables, parents before children (``load_order`` over the ORM foreign keys)."""
    order, _deferred = load_order(fk_edges(tables.values()))
    return order


def policy_exclusions(options: ExportOptions) -> list[ReportExclusion]:
    """Tables that never travel (or were excluded by an option), with the reason."""
    out: list[ReportExclusion] = []
    for entry in iter_entries():
        if entry.policy is not Policy.EXPORT:
            reason = entry.note or f"policy {entry.policy.value}"
            out.append(ReportExclusion(table=entry.table, reason=reason[:512]))
        elif entry.table in options.excluded_tables():
            out.append(ReportExclusion(table=entry.table, reason="excluded by the export options"))
    return out


def _rows(
    bridge: LoopBridge,
    snapshot: Snapshot,
    table: Table,
    plan: ColumnPlan,
    organization_id: UUID,
    tables: Mapping[str, Table],
    options: ExportOptions,
    tracker: ProgressTracker,
    batch_size: int,
    tap: RowTap | None,
) -> Iterator[dict[str, Any]]:
    predicate = scope_predicate(table.name, organization_id, tables, options)
    for batch in bridge.iterate(
        iter_batches(snapshot.session, table, plan.names, predicate, batch_size)
    ):
        shaped = []
        for row in batch:
            if tap is not None:
                tap(row)
            shaped.append(plan.shape(row))
        bridge.run(tracker.batch(rows=len(shaped)))
        yield from shaped


def write_tables(
    writer: ArchiveWriter,
    bridge: LoopBridge,
    snapshot: Snapshot,
    organization_id: UUID,
    tables: Mapping[str, Table],
    options: ExportOptions,
    tracker: ProgressTracker,
    *,
    alembic_revision: str,
    taps: Mapping[str, RowTap] | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> RelationalResult:
    """Runs in the writer thread. Returns row counts and the column exclusions."""
    result = RelationalResult(exclusions=policy_exclusions(options))
    order = [
        name
        for name in export_order(tables)
        if get_entry(name).policy is Policy.EXPORT and name not in options.excluded_tables()
    ]
    tracker.state.tables_total = len(order)
    for name in order:
        table, entry = tables[name], get_entry(name)
        plan = build_plan(table, entry)
        tracker.state.current = name
        rows = _rows(
            bridge,
            snapshot,
            table,
            plan,
            organization_id,
            tables,
            options,
            tracker,
            batch_size,
            (taps or {}).get(name),
        )
        result.counts[name] = writer.add_table(name, rows, alembic_revision=alembic_revision)
        result.exclusions.extend(plan.exclusions())
        tracker.state.tables_done += 1
        bridge.run(tracker.flush())
    tracker.state.current = None
    return result
