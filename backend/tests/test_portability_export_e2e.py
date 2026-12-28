"""End-to-end organization export read back with ``ArchiveReader`` (R17-04, R17-05)."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.portability.archive import ArchiveReader
from app.domains.portability.registry import Policy, iter_entries
from app.domains.portability.services.export.findings import StrictExportError
from app.domains.portability.services.export.objects import REFS_TABLE
from app.domains.portability.services.export.options import ExportOptions
from app.domains.portability.services.export.progress import ExportCancelled, ProgressTracker
from app.domains.portability.services.export.runner import ExportDeps, ExportResult, build_archive
from tests.portability_archive_support import PASSPHRASE, fast_limits
from tests.portability_export_support import (
    CONTENT_A,
    CONTENT_B,
    SECRET_HASH,
    SECRET_KEY_HASH,
    FakeNeo4j,
    FakeQdrant,
    FakeS3,
    MemorySink,
    World,
    make_deps,
    seed_world,
    sha,
)


async def export(
    org: UUID,
    deps: ExportDeps,
    options: ExportOptions | None = None,
    sink: MemorySink | None = None,
) -> tuple[bytes, ExportResult]:
    buffer = io.BytesIO()
    tracker = ProgressTracker(sink or MemorySink(), flush_every=1)
    result = await build_archive(buffer, PASSPHRASE, org, options or ExportOptions(), deps, tracker)
    return buffer.getvalue(), result


def open_archive(data: bytes) -> ArchiveReader:
    reader = ArchiveReader(io.BytesIO(data), PASSPHRASE, fast_limits())
    reader.verify()
    return reader


def storage_for(world: World) -> FakeS3:
    return FakeS3(world.storage)


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    return await seed_world(db_session)


async def test_export_only_org_a_rows(db_session: AsyncSession, world: World) -> None:
    data, result = await export(world.org_a, make_deps(db_session, storage_for(world)))
    reader = open_archive(data)
    manifest = reader.manifest
    assert manifest.source_organization_id == world.org_a
    assert not manifest.options.partial and manifest.options.filters == {}
    assert result.row_counts["documents"] == 3
    docs = list(reader.iter_table_rows("documents"))
    assert {d["id"] for d in docs} == {
        str(world.doc_a1),
        str(world.doc_a2),
        str(world.doc_a_missing),
    }
    assert all(d["organization_id"] == str(world.org_a) for d in docs)
    # children are selected through their parents (chunks have no usable organization filter)
    chunks = list(reader.iter_table_rows("document_chunks"))
    assert {c["document_id"] for c in chunks} == {str(world.doc_a1)}
    assert len(chunks) == 2
    assert len(list(reader.iter_table_rows("citations"))) == 1
    assert len(list(reader.iter_table_rows("chat_messages"))) == 1
    assert len(list(reader.iter_table_rows("chat_sessions"))) == 1
    assert [o["id"] for o in reader.iter_table_rows("organizations")] == [str(world.org_a)]
    # identity: only members of org A (the shared user once, user A), never user B
    users = {u["id"] for u in reader.iter_table_rows("users")}
    assert users == {str(world.user_shared), str(world.user_a)}
    members = list(reader.iter_table_rows("organization_members"))
    assert {m["organization_id"] for m in members} == {str(world.org_a)}


async def test_users_home_organization_is_not_exported(
    db_session: AsyncSession, world: World
) -> None:
    """A multi-org user's home org may be another tenant's: the column is exported as null."""
    from sqlalchemy import update

    from app.models.user import User

    await db_session.execute(
        update(User).where(User.id == world.user_shared).values(organization_id=world.org_b)
    )
    await db_session.commit()
    data, _ = await export(world.org_a, make_deps(db_session, storage_for(world)))
    users = list(open_archive(data).iter_table_rows("users"))
    assert users and all(u["organization_id"] is None for u in users)
    assert str(world.org_b) not in str(users)


async def test_secrets_are_not_in_the_archive(db_session: AsyncSession, world: World) -> None:
    data, _ = await export(world.org_a, make_deps(db_session, storage_for(world)))
    reader = open_archive(data)
    users = list(reader.iter_table_rows("users"))
    assert users and all("hashed_password" not in u for u in users)
    assert all("external_auth_id" not in u for u in users)  # reissue: importer generates it
    keys = list(reader.iter_table_rows("api_keys"))
    assert len(keys) == 1 and keys[0]["key_prefix"] == "[redacted]"
    blob = b"".join(m.stream.read() for m in reader.walk())
    for secret in (SECRET_HASH, SECRET_KEY_HASH):
        assert secret.encode() not in blob
    assert b"other-org-hash-0001" not in blob


async def test_objects_deduplicated_and_mapped(db_session: AsyncSession, world: World) -> None:
    deps = make_deps(db_session, storage_for(world))
    data, result = await export(world.org_a, deps)
    reader = open_archive(data)
    stored = {sha_ for sha_, stream in reader.iter_objects() if stream.read()}
    assert stored == {sha(CONTENT_A), sha(b"\x89PNG-face")}  # one copy for both documents
    assert sha(CONTENT_B) not in stored
    refs = {(r["table"], r["row_id"]): r for r in reader.iter_table_rows(REFS_TABLE)}
    assert refs[("documents", str(world.doc_a1))]["sha256"] == sha(CONTENT_A)
    assert refs[("documents", str(world.doc_a2))]["sha256"] == sha(CONTENT_A)
    assert refs[("documents", str(world.doc_a1))]["key"] == world.key_a("one.pdf")
    missing = refs[("documents", str(world.doc_a_missing))]
    assert missing["status"] == "missing" and missing["sha256"] is None
    avatar = refs[("users", str(world.user_shared))]
    assert avatar["column"] == "avatar_url" and avatar["status"] == "stored"
    warnings = reader.report.warnings
    assert any(str(world.doc_a_missing) in w and "missing" in w for w in warnings)
    assert all("uploads/" not in w for w in warnings)  # never a storage key
    assert result.warnings == warnings


async def test_strict_fails_on_missing_object(db_session: AsyncSession, world: World) -> None:
    deps = make_deps(db_session, storage_for(world))
    with pytest.raises(StrictExportError):
        await export(world.org_a, deps, ExportOptions(strict=True))


async def test_strict_passes_when_everything_is_readable(
    db_session: AsyncSession, world: World
) -> None:
    storage = storage_for(world)
    storage.objects[world.key_a("gone.pdf")] = b"now present"
    _, result = await export(
        world.org_a,
        make_deps(db_session, storage),
        ExportOptions(strict=True, include_vectors=False),
    )
    assert not any("missing" in w for w in result.warnings)


async def test_manifest_records_options_and_partial_filters(
    db_session: AsyncSession, world: World
) -> None:
    options = ExportOptions(
        exclude_evaluation_results=True,
        date_from=datetime.now(UTC) + timedelta(days=1),  # nothing is newer than tomorrow
        date_scopes=frozenset({"chat"}),
        include_objects=False,
        include_graph=False,
    )
    data, _ = await export(world.org_a, make_deps(db_session), options)
    reader = open_archive(data)
    opts = reader.manifest.options
    assert opts.partial and not opts.include_objects and not opts.include_graph
    assert opts.filters["date_range"]["tables"] == ["chat_messages", "message_feedback"]
    assert opts.filters["excluded_tables"] == ["evaluation_results", "safety_eval_results"]
    assert list(reader.iter_table_rows("chat_messages")) == []
    assert list(reader.iter_table_rows("citations")) == []  # follows its filtered parent
    assert len(list(reader.iter_table_rows("chat_sessions"))) == 1
    assert "tables/evaluation_results.ndjson" not in reader.manifest.file_map()
    assert {r["status"] for r in reader.iter_table_rows(REFS_TABLE)} == {"skipped"}
    reasons = {(e.table, e.reason) for e in reader.report.excluded}
    assert ("evaluation_results", "excluded by the export options") in reasons


async def test_date_range_keeps_rows_inside(db_session: AsyncSession, world: World) -> None:
    options = ExportOptions(
        date_from=datetime.now(UTC) - timedelta(days=1),
        date_to=datetime.now(UTC) + timedelta(days=1),
        include_objects=False,
    )
    data, _ = await export(world.org_a, make_deps(db_session), options)
    reader = open_archive(data)
    assert len(list(reader.iter_table_rows("chat_messages"))) == 1
    assert len(list(reader.iter_table_rows("citations"))) == 1


async def test_report_lists_excluded_tables_and_columns(
    db_session: AsyncSession, world: World
) -> None:
    data, _ = await export(world.org_a, make_deps(db_session, storage_for(world)))
    excluded = open_archive(data).report.excluded
    tables = {e.table for e in excluded if e.column is None}
    skipped = {e.table for e in iter_entries() if e.policy is not Policy.EXPORT}
    assert tables == skipped
    cols = {(e.table, e.column) for e in excluded if e.column}
    assert ("users", "hashed_password") in cols and ("api_keys", "key_prefix") in cols
    assert all(e.reason for e in excluded)


async def test_every_exported_table_has_a_file(db_session: AsyncSession, world: World) -> None:
    data, _ = await export(world.org_a, make_deps(db_session, storage_for(world)))
    files = open_archive(data).manifest.file_map()
    for entry in iter_entries():
        assert (f"tables/{entry.table}.ndjson" in files) is (entry.policy is Policy.EXPORT)
    assert files["tables/documents.ndjson"].alembic_revision
    assert REFS_TABLE in {p.split("/")[-1][:-7] for p in files if p.startswith("tables/")}


async def test_vectors_exported_with_org_filter(db_session: AsyncSession, world: World) -> None:
    org = str(world.org_a)
    points = [
        (f"p{i}", [0.1 * i, 0.2], {"organization_id": org, "chunk_id": str(i)}) for i in range(3)
    ]
    points.append(("alien", [9.0, 9.0], {"organization_id": str(world.org_b)}))
    qdrant = FakeQdrant(points)
    deps = make_deps(db_session, storage_for(world), qdrant)
    data, result = await export(world.org_a, deps)
    reader = open_archive(data)
    assert result.vector_points == 3
    name = next(p for p in reader.manifest.file_map() if p.startswith("vectors/"))
    assert name == "vectors/legacy.ndjson"
    rows = list(reader.iter_vector_rows("legacy"))
    assert [r["id"] for r in rows] == ["p0", "p1", "p2"]
    assert rows[1]["vector"] == [0.1, 0.2] and rows[1]["payload"]["chunk_id"] == "1"
    embedding = reader.manifest.embedding
    assert embedding is not None and embedding.vector_size > 0 and embedding.distance
    assert qdrant.calls[0]["scroll_filter"].must[0].key == "organization_id"
    assert qdrant.calls[0]["scroll_filter"].must[0].match.value == org
    warnings = reader.report.warnings
    assert any("another organization" in w for w in warnings)
    assert any("differ by" in w and "(3)" in w and "(2)" in w for w in warnings)


async def test_vector_failure_is_a_problem(db_session: AsyncSession, world: World) -> None:
    deps = make_deps(db_session, storage_for(world), FakeQdrant([], fail=True))
    data, _ = await export(world.org_a, deps)
    assert any("could not be read" in w for w in open_archive(data).report.warnings)
    with pytest.raises(StrictExportError):
        await export(world.org_a, deps, ExportOptions(strict=True))


async def test_vectors_without_client_is_a_problem(db_session: AsyncSession, world: World) -> None:
    data, result = await export(world.org_a, make_deps(db_session, storage_for(world)))
    assert result.vector_points == 0
    assert any("vector store is not available" in w for w in open_archive(data).report.warnings)


async def test_graph_skipped_when_disabled(db_session: AsyncSession, world: World) -> None:
    data, _ = await export(world.org_a, make_deps(db_session, storage_for(world)))
    reader = open_archive(data)
    assert "graph/nodes.ndjson" not in reader.manifest.file_map()
    assert any("graph export skipped" in w for w in reader.report.warnings)
    assert "graph" not in reader.manifest.features


async def test_graph_exported_with_fake_driver(db_session: AsyncSession, world: World) -> None:
    class Temporal:
        def iso_format(self) -> str:
            return "2026-01-02T03:04:05Z"

    nodes: list[dict[str, Any]] = [
        {"id": f"4:x:{i}", "labels": ["Entity", "Chunk"], "properties": {"n": i, "t": Temporal()}}
        for i in range(3)
    ]
    edges = [
        {"id": "5:x:0", "type": "MENTIONS", "start_id": "4:x:0", "end_id": "4:x:1",
         "properties": {"w": [1, 2], "o": {"k": object.__name__}, "s": None}},
    ]  # fmt: skip
    driver = FakeNeo4j(nodes, edges)
    data, result = await export(
        world.org_a, make_deps(db_session, storage_for(world), graph=driver)
    )
    reader = open_archive(data)
    got = list(reader.iter_graph_nodes())
    assert [n["id"] for n in got] == ["4:x:0", "4:x:1", "4:x:2"]
    assert got[0]["labels"] == ["Chunk", "Entity"] and got[0]["properties"]["t"].startswith("2026")
    rel = list(reader.iter_graph_relationships())
    assert rel[0]["start"] == "4:x:0" and rel[0]["end"] == "4:x:1" and rel[0]["type"] == "MENTIONS"
    assert (result.graph_nodes, result.graph_relationships) == (3, 1)
    assert "graph" in reader.manifest.features
    assert driver.queries[0][1]["org"] == str(world.org_a)


async def test_graph_failure_is_a_problem(db_session: AsyncSession, world: World) -> None:
    driver = FakeNeo4j([], [], fail=True)
    deps = make_deps(db_session, storage_for(world), graph=driver)
    data, result = await export(world.org_a, deps)
    assert (result.graph_nodes, result.graph_relationships) == (0, 0)
    assert any("graph could not be read" in w for w in open_archive(data).report.warnings)


async def test_changes_after_snapshot_are_listed(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.portability.services.export import changes as changes_mod

    monkeypatch.setattr(changes_mod, "MAX_CHANGES", 1)
    # every seeded document counts as changed when the snapshot lies before them
    from app.domains.portability.services.export import runner

    real = runner.changes_after

    async def late(session: AsyncSession, org: UUID, at: datetime) -> Any:
        return await real(session, org, at - timedelta(days=1))

    monkeypatch.setattr(runner, "changes_after", late)
    data, _ = await export(world.org_a, make_deps(db_session, storage_for(world)))
    report = open_archive(data).report
    assert len(report.changed_after_snapshot) == 1 and report.changes_truncated
    assert report.changed_after_snapshot[0].table == "documents"
    assert report.changed_after_snapshot[0].change == "created"


async def test_no_changes_means_empty_list(db_session: AsyncSession, world: World) -> None:
    data, _ = await export(world.org_a, make_deps(db_session, storage_for(world)))
    report = open_archive(data).report
    assert report.changed_after_snapshot == [] and not report.changes_truncated


async def test_updated_document_is_marked_updated(db_session: AsyncSession, world: World) -> None:
    from app.domains.portability.services.export.changes import changes_after
    from app.models.document import Document

    document = await db_session.get(Document, world.doc_a1)
    assert document is not None
    document.created_at = datetime.now(UTC) - timedelta(days=2)
    document.updated_at = datetime.now(UTC)
    await db_session.commit()
    since = datetime.now(UTC) - timedelta(hours=1)
    changes, truncated = await changes_after(db_session, world.org_a, since)
    assert [(c.id, c.change) for c in changes if c.id == str(world.doc_a1)] == [
        (str(world.doc_a1), "updated")
    ]
    assert not truncated


async def test_cancel_between_batches(db_session: AsyncSession, world: World) -> None:
    sink = MemorySink(cancel_after=3)
    with pytest.raises(ExportCancelled):
        await export(world.org_a, make_deps(db_session, storage_for(world)), sink=sink)
    assert sink.checks == 4  # stopped at the first check after the request
    assert sink.published  # progress was reported before the stop


async def test_progress_reports_stages_and_counts(db_session: AsyncSession, world: World) -> None:
    sink = MemorySink()
    await export(world.org_a, make_deps(db_session, storage_for(world), FakeQdrant([])), sink=sink)
    stages = [s for s, _ in sink.published]
    for expected in ("tables", "objects", "vectors", "graph", "finalize"):
        assert expected in stages
    final = sink.published[-1][1]
    assert final["rows"] > 0 and final["objects"] == 3 and final["tables_done"] > 100
    assert final["tables_total"] == final["tables_done"]


async def test_wrong_scope_never_leaks_org_b(db_session: AsyncSession, world: World) -> None:
    data, _ = await export(world.org_b, make_deps(db_session, storage_for(world)))
    reader = open_archive(data)
    assert {d["id"] for d in reader.iter_table_rows("documents")} == {str(world.doc_b)}
    assert str(world.doc_a1) not in json.dumps(list(reader.iter_table_rows("citations")))
    assert {u["id"] for u in reader.iter_table_rows("users")} == {
        str(world.user_shared),
        str(world.user_b),
    }


async def test_unknown_org_exports_empty_archive(db_session: AsyncSession, world: World) -> None:
    data, result = await export(uuid4(), make_deps(db_session, FakeS3()))
    assert result.row_counts["documents"] == 0
    assert open_archive(data).manifest.file_map()


async def test_vectors_and_graph_page_through_results(
    db_session: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.portability.services.export import graph, vectors

    monkeypatch.setattr(vectors, "PAGE_SIZE", 1)
    monkeypatch.setattr(graph, "PAGE_SIZE", 2)
    org = str(world.org_a)
    points = [(f"p{i}", [float(i)], {"organization_id": org}) for i in range(2)]
    nodes = [{"id": f"n{i}", "labels": ["A"], "properties": {}} for i in range(3)]
    deps = make_deps(db_session, storage_for(world), FakeQdrant(points), FakeNeo4j(nodes, []))
    data, result = await export(world.org_a, deps)
    reader = open_archive(data)
    assert [r["id"] for r in reader.iter_vector_rows("legacy")] == ["p0", "p1"]
    assert [n["id"] for n in reader.iter_graph_nodes()] == ["n0", "n1", "n2"]
    # two points and two chunks of the world: no difference is reported
    assert not any("differ by" in w for w in reader.report.warnings)
    assert result.vector_points == 2


@pytest.mark.parametrize("stage", ["vectors", "graph"])
async def test_cancel_inside_vector_and_graph_stages(
    db_session: AsyncSession, world: World, stage: str
) -> None:
    from tests.portability_export_support import StageCancelSink

    org = str(world.org_a)
    deps = make_deps(
        db_session,
        storage_for(world),
        FakeQdrant([("p", [1.0], {"organization_id": org})]),
        FakeNeo4j([{"id": "n", "labels": ["A"], "properties": {}}], []),
    )
    with pytest.raises(ExportCancelled):
        await export(world.org_a, deps, sink=StageCancelSink(stage))
