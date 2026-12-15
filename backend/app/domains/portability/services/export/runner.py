"""Build one organization archive (R17-04, R17-05).

Stages, in order, with progress and cancellation after every batch:

1. ``tables``: relational rows from one REPEATABLE READ snapshot (tenant bound), registry
   order, file and avatar references collected on the way;
2. ``objects``: stored files, hashed and written once under ``objects/<sha256>``;
3. ``vectors``: the active generation's points for the organization;
4. ``graph``: organization-scoped nodes and relationships when the graph is enabled;
5. ``finalize``: documents changed after the snapshot, then ``report.json`` and the manifest.

The writer is synchronous and runs in a worker thread; every database or network read is a
coroutine run on the caller's event loop through ``LoopBridge``.
"""

from __future__ import annotations

import asyncio
import hashlib
import socket
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, BinaryIO
from uuid import UUID

from sqlalchemy import Table

from app.core.config import settings
from app.domains.portability.archive import (
    ArchiveLimits,
    ArchiveWriter,
    Manifest,
    ManifestMeta,
    ManifestOptions,
    Report,
    ReportChange,
)
from app.domains.portability.services.export import objects as objects_stage
from app.domains.portability.services.export.bridge import LoopBridge
from app.domains.portability.services.export.changes import changes_after
from app.domains.portability.services.export.findings import Findings
from app.domains.portability.services.export.graph import write_graph
from app.domains.portability.services.export.options import ExportOptions
from app.domains.portability.services.export.progress import ProgressTracker
from app.domains.portability.services.export.relational import write_tables
from app.domains.portability.services.export.snapshot import (
    SessionFactory,
    Snapshot,
    open_snapshot,
)
from app.domains.portability.services.export.vectors import (
    VectorSource,
    embedding_info,
    resolve_source,
    write_vectors,
)


@dataclass(slots=True)
class ExportDeps:
    """Clients and factories the export uses; every one can be replaced in tests."""

    tables: Mapping[str, Table]
    limits: ArchiveLimits
    session_factory: SessionFactory | None = None
    storage_client: Any | None = None
    qdrant_client: Any | None = None
    graph_driver: Any | None = None
    batch_size: int = 1000


@dataclass(slots=True)
class ExportResult:
    manifest: Manifest
    ciphertext_sha256: str
    ciphertext_size: int
    row_counts: dict[str, int] = field(default_factory=dict)
    vector_points: int = 0
    graph_nodes: int = 0
    graph_relationships: int = 0
    warnings: list[str] = field(default_factory=list)


def instance_id() -> str:
    """A stable, non-secret label of this installation (hash of the host name)."""
    return "instance-" + hashlib.sha256(socket.gethostname().encode()).hexdigest()[:16]


def alembic_head() -> str:
    from app.ops.restore_verify import expected_head

    return expected_head()


async def build_archive(
    sink: BinaryIO,
    passphrase: str,
    organization_id: UUID,
    options: ExportOptions,
    deps: ExportDeps,
    tracker: ProgressTracker,
) -> ExportResult:
    source = await resolve_source(organization_id) if options.include_vectors else None
    bridge = LoopBridge(asyncio.get_running_loop())
    try:
        return await asyncio.to_thread(
            _write, bridge, sink, passphrase, organization_id, options, deps, tracker, source
        )
    except asyncio.CancelledError:
        bridge.close()  # the writer thread must not wait on a loop that stopped caring
        raise


def _write(
    bridge: LoopBridge,
    sink: BinaryIO,
    passphrase: str,
    organization_id: UUID,
    options: ExportOptions,
    deps: ExportDeps,
    tracker: ProgressTracker,
    source: VectorSource | None,
) -> ExportResult:
    findings = Findings()
    collector = objects_stage.ObjectRefCollector()
    head = alembic_head()
    with ArchiveWriter(sink, passphrase, deps.limits) as writer:
        bridge.run(tracker.stage("tables"))
        cm = open_snapshot(organization_id, session_factory=deps.session_factory)
        snapshot: Snapshot = bridge.run(cm.__aenter__())
        try:
            relational = write_tables(
                writer,
                bridge,
                snapshot,
                organization_id,
                deps.tables,
                options,
                tracker,
                alembic_revision=head,
                taps=collector.taps(),
                batch_size=deps.batch_size,
            )
        finally:
            bridge.run(cm.__aexit__(None, None, None))
        points = nodes = edges = 0
        features = ["relational"]
        bridge.run(tracker.stage("objects"))
        objects_stage.write_objects(
            writer,
            bridge,
            deps.storage_client,
            collector.refs,
            organization_id,
            tracker,
            findings,
            include_objects=options.include_objects,
        )
        writer.add_table(objects_stage.REFS_TABLE, (r.as_row() for r in collector.refs))
        if options.include_objects:
            features.append("objects")
        embedding = None
        if source is not None:
            bridge.run(tracker.stage("vectors"))
            points = write_vectors(
                writer,
                bridge,
                deps.qdrant_client,
                source,
                organization_id,
                relational.counts.get("document_chunks", 0),
                tracker,
                findings,
            )
            embedding = embedding_info(source)
            features.append("vectors")
        if options.include_graph:
            bridge.run(tracker.stage("graph"))
            nodes, edges = write_graph(
                writer, bridge, deps.graph_driver, organization_id, tracker, findings
            )
            if deps.graph_driver is not None:
                features.append("graph")
        bridge.run(tracker.stage("finalize"))
        changes, truncated = bridge.run(
            _changes(organization_id, snapshot.snapshot_at, deps.session_factory)
        )
        findings.enforce(options.strict)
        meta = ManifestMeta(
            source_app_version=settings.api_version,
            alembic_head=head,
            source_instance_id=instance_id(),
            source_organization_id=organization_id,
            exported_at=datetime.now(UTC),
            snapshot_at=snapshot.snapshot_at,
            options=ManifestOptions(
                partial=options.partial,
                include_objects=options.include_objects,
                include_vectors=options.include_vectors,
                include_graph=options.include_graph,
                filters=options.filters(),
            ),
            embedding=embedding,
            features=features,
        )
        report = Report(
            excluded=relational.exclusions,
            warnings=findings.warnings,
            changed_after_snapshot=changes,
            changes_truncated=truncated,
        )
        manifest = writer.finish(meta, report)
        stream = writer.result
    return ExportResult(
        manifest=manifest,
        ciphertext_sha256=stream.sha256,
        ciphertext_size=stream.ciphertext_bytes,
        row_counts=relational.counts,
        vector_points=points,
        graph_nodes=nodes,
        graph_relationships=edges,
        warnings=findings.warnings,
    )


async def _changes(
    organization_id: UUID, snapshot_at: datetime, factory: SessionFactory | None
) -> tuple[list[ReportChange], bool]:
    """Read after the snapshot ended, through a fresh primary session of the tenant."""
    from app.db.tenant_context import bind_session_tenant

    if factory is None:
        from app.db.session import SessionLocal

        factory = SessionLocal
    session = factory()
    try:
        bind_session_tenant(session, organization_id)
        return await changes_after(session, organization_id, snapshot_at)
    finally:
        await session.close()
