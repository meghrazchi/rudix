"""The single streaming pass over a verified archive that feeds the validation sinks (R17-06).

Nothing is written to tenant tables. Table rows are upcast and decoded in batches and handed
to the sinks; stored objects go to the malware scanner; the object reference table is tallied.
The reader has already proven integrity (``verify``), so this pass only interprets content.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import batched
from typing import Any

from sqlalchemy import Table

from app.domains.portability.archive import ArchiveEncodingError, ArchiveLimits, ArchiveReader
from app.domains.portability.archive.encoding import iter_ndjson
from app.domains.portability.registry import Policy, get_entry, table_names
from app.domains.portability.services.export.objects import REFS_TABLE
from app.domains.portability.services.import_.malware import ObjectScanner
from app.domains.portability.services.import_.rows import TableNormalizer, UnknownRevision
from app.domains.portability.services.import_.sinks import Issues, RowSink

BATCH_ROWS = 500


@dataclass(slots=True)
class ScanOutcome:
    normalizers: dict[str, TableNormalizer] = field(default_factory=dict)
    unknown_tables: list[str] = field(default_factory=list)
    unexpected_tables: list[str] = field(default_factory=list)
    broken_tables: set[str] = field(default_factory=set)
    objects: int = 0
    object_bytes: int = 0
    unavailable_refs: int = 0


@dataclass(slots=True)
class WalkContext:
    tables: Mapping[str, Table]
    chain: Sequence[str]
    limits: ArchiveLimits
    issues: Issues
    sinks: Sequence[RowSink]
    scanner: ObjectScanner
    checkpoint: Callable[[str], None]


def walk_archive(reader: ArchiveReader, ctx: WalkContext) -> ScanOutcome:
    manifest = reader.manifest
    files = manifest.file_map()
    outcome = ScanOutcome()
    known = table_names()
    for member in reader.walk():
        if member.kind == "object":
            outcome.objects += 1
            outcome.object_bytes += member.size
            ctx.scanner.scan(member.key, member.size, member.stream)
        elif member.kind == "table":
            name = member.key
            ctx.checkpoint(name)
            rows = iter_ndjson(member.stream, ctx.limits.max_row_bytes)
            if name == REFS_TABLE:
                outcome.unavailable_refs += sum(1 for r in rows if r.get("status") != "stored")
            elif name not in known:
                outcome.unknown_tables.append(name)
            elif get_entry(name).policy is not Policy.EXPORT or name not in ctx.tables:
                outcome.unexpected_tables.append(name)
            else:
                revision = files[member.path].alembic_revision or manifest.alembic_head
                _read_table(name, revision, rows, ctx, outcome)
    ctx.scanner.finish()
    for sink in ctx.sinks:
        sink.finish()
    return outcome


def _read_table(
    name: str,
    revision: str,
    rows: Any,
    ctx: WalkContext,
    outcome: ScanOutcome,
) -> None:
    try:
        norm = TableNormalizer.build(ctx.tables[name], get_entry(name), revision, ctx.chain)
    except UnknownRevision:
        outcome.broken_tables.add(name)
        ctx.issues.add(
            "error",
            "unknown_table_revision",
            "The table was written at a schema revision this release does not know.",
            table=name,
        )
        return
    outcome.normalizers[name] = norm
    try:
        for chunk in batched(rows, BATCH_ROWS):
            batch = [norm.normalize(raw) for raw in chunk]
            for sink in ctx.sinks:
                sink.rows(name, batch)
    except ArchiveEncodingError:
        outcome.broken_tables.add(name)
        ctx.issues.add(
            "error",
            "invalid_row_value",
            "A row holds a value that does not fit its column type.",
            table=name,
        )
    for sink in ctx.sinks:
        sink.end_table(name)
    _table_issues(name, norm, ctx.issues)


def _table_issues(name: str, norm: TableNormalizer, issues: Issues) -> None:
    if norm.unknown_columns:
        issues.add(
            "warning",
            "unknown_columns_skipped",
            "Columns this release does not know are skipped: "
            + ", ".join(sorted(norm.unknown_columns)[:20]),
            table=name,
            count=len(norm.unknown_columns),
        )
    for column in sorted(norm.required_missing):
        issues.add(
            "error",
            "missing_required_column",
            "A required column is missing and has no default.",
            table=name,
            column=column,
        )
