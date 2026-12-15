"""Validate one uploaded archive against this instance and build the import plan (R17-06).

``validate_archive`` verifies the archive (decrypt and checksums), checks format and schema
revision, makes one streaming pass over the content (``walk``), runs the database checks and
returns an ``ImportValidationReport`` with an ``ImportPlan``. Nothing is written to tenant
tables. A verification failure returns a report with one safe error and no plan.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import Table
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.documents.services.malware_scan import MalwareScanService
from app.domains.portability.archive import ArchiveError, ArchiveLimits, ArchiveReader
from app.domains.portability.archive.manifest import EmbeddingInfo, FileEntry, Manifest
from app.domains.portability.registry import Policy, get_entry, table_names
from app.domains.portability.services.export.bridge import LoopBridge
from app.domains.portability.services.import_ import db_checks, embedding, followups, planner
from app.domains.portability.services.import_.collisions import CollisionSink
from app.domains.portability.services.import_.compat import (
    TargetSchema,
    check_head,
    minor_is_newer,
)
from app.domains.portability.services.import_.fk import ForeignKeySink
from app.domains.portability.services.import_.malware import ObjectScanner
from app.domains.portability.services.import_.quota import check_quota
from app.domains.portability.services.import_.schemas import (
    ArchiveSummary,
    GraphPlan,
    ImportPlan,
    ImportValidationReport,
    ObjectsPlan,
)
from app.domains.portability.services.import_.sinks import FactsSink, Issues
from app.domains.portability.services.import_.walk import WalkContext, walk_archive

StageHook = Callable[[str], Awaitable[None]]
TargetEmbedding = Callable[[], Awaitable[EmbeddingInfo | None]]
Checkpoint = Callable[[str], None]


@dataclass(slots=True)
class ValidationDeps:
    tables: Mapping[str, Table]
    limits: ArchiveLimits
    schema: TargetSchema
    session: AsyncSession
    stage: StageHook
    checkpoint: Checkpoint
    target_embedding: TargetEmbedding = embedding.target_embedding
    scanner_service: MalwareScanService | None = None


def summary_of(manifest: Manifest, ciphertext_sha256: str | None) -> ArchiveSummary:
    return ArchiveSummary(
        format_version=manifest.format_version,
        source_app_version=manifest.source_app_version,
        alembic_head=manifest.alembic_head,
        exported_at=manifest.exported_at.isoformat(),
        partial=manifest.options.partial,
        features=list(manifest.features),
        total_rows=sum(f.rows or 0 for f in manifest.files),
        ciphertext_sha256=ciphertext_sha256,
    )


def failure(code: str, message: str) -> ImportValidationReport:
    issues = Issues()
    issues.add("error", code, message)
    return ImportValidationReport(
        ok=False,
        errors=issues.of("error"),
        checks=planner.check_results(issues.items, scan_enabled=settings.malware_scan_enabled),
    )


async def validate_archive(
    source: Path | BinaryIO,
    passphrase: str,
    deps: ValidationDeps,
    *,
    ciphertext_sha256: str | None = None,
) -> ImportValidationReport:
    reader = ArchiveReader(source, passphrase, deps.limits)
    await deps.stage("verifying")
    try:
        manifest = await asyncio.to_thread(reader.verify)
    except ArchiveError as exc:
        return failure(exc.code, exc.message)
    issues = Issues()
    summary = summary_of(manifest, ciphertext_sha256)
    if minor_is_newer(manifest.format_version):
        issues.add(
            "warning",
            "format_newer_minor",
            "The archive uses a newer minor format; content this release does not know is skipped.",
        )
    if manifest.options.partial:
        issues.add("info", "partial_archive", "The archive was exported with filters (partial).")
    head_issue = check_head(manifest.alembic_head, manifest.source_app_version, deps.schema)
    if head_issue is not None:
        issues.items.append(head_issue)
        return _report(issues, summary, None)
    await deps.stage("validating")
    plan = await _scan_and_plan(reader, manifest, deps, issues)
    return _report(issues, summary, plan)


def _report(
    issues: Issues, summary: ArchiveSummary, plan: ImportPlan | None
) -> ImportValidationReport:
    return ImportValidationReport(
        ok=not issues.has_errors,
        archive=summary,
        errors=issues.of("error"),
        warnings=issues.of("warning"),
        infos=issues.of("info"),
        checks=planner.check_results(issues.items, scan_enabled=settings.malware_scan_enabled),
        plan=plan,
    )


async def _scan_and_plan(
    reader: ArchiveReader, manifest: Manifest, deps: ValidationDeps, issues: Issues
) -> ImportPlan:
    loop = asyncio.get_running_loop()
    bridge = LoopBridge(loop)
    files = manifest.file_map()
    present = {
        path.removeprefix("tables/").removesuffix(".ndjson")
        for path, entry in files.items()
        if entry.kind == "table"
    }
    known = {n for n in present if n in table_names() and n in deps.tables}
    exported = {n for n in known if get_entry(n).policy is Policy.EXPORT}
    facts = FactsSink()
    fk = ForeignKeySink(deps.tables, exported, issues, partial=manifest.options.partial)
    collisions = CollisionSink(bridge.run, deps.session, deps.tables)
    scanner = ObjectScanner(bridge.run, issues, deps.scanner_service)
    ctx = WalkContext(
        tables=deps.tables,
        chain=deps.schema.chain,
        limits=deps.limits,
        issues=issues,
        sinks=[facts, fk, collisions],
        scanner=scanner,
        checkpoint=deps.checkpoint,
    )
    outcome = await asyncio.to_thread(walk_archive, reader, ctx)
    if outcome.unknown_tables:
        issues.add(
            "warning",
            "unknown_table",
            "Tables this release does not know are skipped: "
            + ", ".join(sorted(outcome.unknown_tables)[:20]),
            count=len(outcome.unknown_tables),
        )
    if outcome.unexpected_tables:
        issues.add(
            "warning",
            "unexpected_table",
            "Tables that are never imported are skipped: "
            + ", ".join(sorted(outcome.unexpected_tables)[:20]),
            count=len(outcome.unexpected_tables),
        )
    counts = {
        p.removeprefix("tables/").removesuffix(".ndjson"): f.rows or 0
        for p, f in files.items()
        if f.kind == "table"
    }
    vector_points = sum(f.rows or 0 for f in files.values() if f.kind == "vectors")
    session = deps.session
    org_plan = await db_checks.check_organization(session, facts.facts, issues)
    identity = await db_checks.check_identity(session, facts.facts, issues)
    skipped = await db_checks.check_references(session, facts.facts, issues)
    check_quota(facts.facts, outcome.object_bytes, issues)
    decision = embedding.decide(
        manifest,
        await deps.target_embedding(),
        chunks=counts.get("document_chunks", 0),
        vector_points=vector_points,
    )
    return ImportPlan(
        format_version=manifest.format_version,
        source_alembic_head=manifest.alembic_head,
        target_alembic_head=deps.schema.head,
        id_mode=collisions.id_mode,
        id_collisions=dict(sorted(collisions.counts.items())),
        organization=org_plan,
        tables=planner.table_plans(
            counts, outcome.normalizers, skipped, users_to_create=identity.to_create
        ),
        unknown_tables=sorted(outcome.unknown_tables),
        skipped_rows=skipped,
        objects=ObjectsPlan(
            in_archive=outcome.objects,
            bytes=outcome.object_bytes,
            scanned=scanner.stats.scanned,
            unscanned=scanner.stats.unscanned,
            unavailable_references=outcome.unavailable_refs,
        ),
        embedding=decision,
        graph=_graph(files),
        identity=identity,
        unmapped_user_references=fk.unmapped_users,
        follow_ups=followups.build_follow_ups(counts, identity.to_create),
    )


def _graph(files: Mapping[str, FileEntry]) -> GraphPlan:
    nodes = files.get("graph/nodes.ndjson")
    edges = files.get("graph/relationships.ndjson")
    return GraphPlan(
        nodes=(nodes.rows or 0) if nodes else 0,
        relationships=(edges.rows or 0) if edges else 0,
    )
