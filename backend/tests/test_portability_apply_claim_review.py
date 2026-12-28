"""Apply review (R17-07): claim, files, verification, resume branches, unavailable files."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4, uuid5

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import import_apply as ia
from app.core.config import settings
from app.domains.portability.archive import ArchiveReader
from app.domains.portability.registry import get_entry
from app.domains.portability.services.apply import keys, objects, stream, verify
from app.domains.portability.services.apply.ids import IdMapper
from app.domains.portability.services.apply.progress import ApplyState
from app.domains.portability.services.apply.stream import ObjectRefRow
from app.domains.portability.services.apply.transform import TableTransformer, TransformContext
from app.domains.portability.services.import_.compat import load_target_schema
from app.models.portability import WorkspacePortabilityJob
from tests.portability_apply_crash import Crash, fail_on_call
from tests.portability_apply_scenario import T, build, imported
from tests.portability_apply_support import export_world
from tests.portability_archive_support import PASSPHRASE, fast_limits
from tests.portability_export_support import World
from tests.portability_import_support import rewrite_archive

pytest_plugins = ["tests.portability_apply_scenario"]


async def test_a_live_running_job_is_not_claimed_twice_but_a_stale_one_resumes(
    db_session: AsyncSession, world: World, target: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    sc = await build(db_session, world, target)
    with monkeypatch.context() as m:
        fail_on_call(m, 40, Crash())
        with pytest.raises(Crash):
            await sc.apply()
    assert (await sc.job()).status == "running"
    assert await sc.apply() == "skipped"  # the heartbeat is fresh: another worker owns it
    old = datetime.now(UTC) - timedelta(seconds=settings.portability_job_stale_seconds + 60)
    await target.execute(
        update(WorkspacePortabilityJob)
        .where(WorkspacePortabilityJob.id == sc.job_id)
        .values(updated_at=old)
    )
    await target.commit()
    assert await sc.apply() == "completed"
    assert await sc.count("documents", organization_id=await sc.org()) == 3


async def test_a_claim_lost_to_another_delivery_is_skipped(
    db_session: AsyncSession, world: World, target: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    sc = await build(db_session, world, target, extras=False)

    async def other_delivery(env: Any) -> bool:
        async with env.session_factory() as session:
            await session.execute(
                update(WorkspacePortabilityJob)
                .where(WorkspacePortabilityJob.id == sc.job_id)
                .values(status="running")
            )
            await session.commit()
        return True

    monkeypatch.setattr(ia, "_may_start", other_delivery)
    assert await sc.apply() == "skipped"
    assert await sc.count("organizations", id=ia.organization_id_for(sc.job_id)) == 0


@pytest.mark.parametrize("call", [135, 136, 137, 138])
async def test_resume_skips_every_part_that_was_already_loaded(
    db_session: AsyncSession,
    world: World,
    target: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    call: int,
) -> None:
    # 135: after the patches, 136: after the files, 137: after the vectors, 138: after nodes
    sc = await build(db_session, world, target, vectors=True, graph=True)
    monkeypatch.setattr(settings, "portability_job_stale_seconds", 0)
    with monkeypatch.context() as m:
        fail_on_call(m, call, Crash())
        with pytest.raises(Crash):
            await sc.apply()
    assert await sc.apply() == "completed"
    org = await imported(sc)
    assert await sc.count("documents", organization_id=org) == 3
    result = (await sc.job()).progress_json["result"]
    assert result["vectors"] == 2 and result["graph"]["nodes"] == 2


async def test_resume_after_the_whole_load_skips_the_relationships_too(
    db_session: AsyncSession, world: World, target: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    sc = await build(db_session, world, target, vectors=True, graph=True)
    monkeypatch.setattr(settings, "portability_job_stale_seconds", 0)

    async def stop(run: Any) -> Any:
        raise Crash

    with monkeypatch.context() as m:
        m.setattr(ia, "verify_import", stop)
        with pytest.raises(Crash):
            await sc.apply()
    sent = len(sc.graph.queries) if sc.graph else 0
    assert await sc.apply() == "completed"
    assert sc.graph is not None and len(sc.graph.queries) == sent  # nothing was merged twice
    assert (await sc.job()).progress_json["result"]["graph"]["relationships"] == 2


async def test_archive_without_files_finishes_the_tables_at_the_end_of_the_stream(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target, objects=False)
    assert await sc.apply() == "completed"
    org = await imported(sc)
    assert await sc.count("documents", organization_id=org) == 3
    assert not [k for k in sc.store.objects if k.startswith("uploads/")]


def _ref(row_id: str, key: str) -> ObjectRefRow:
    return ObjectRefRow("documents", "storage_object_key", row_id, key, "s" * 64, 3)


class _Store:
    def __init__(self) -> None:
        self.put: list[str] = []

    def put_object(self, *, Key: str, **_: Any) -> None:
        self.put.append(Key)


class _Control:
    async def batch_done(self, state: ApplyState, *, rows: int = 0) -> None:
        return None


def _object_run(org: Any, refs: dict[str, list[ObjectRefRow]], store: _Store) -> Any:
    return SimpleNamespace(
        env=SimpleNamespace(storage_client=store, bucket="b"), state=ApplyState(), seen={},
        refs_by_sha=refs, new_org=org, ids=IdMapper("preserve", org, {}), control=_Control(),
        identity=SimpleNamespace(user_map={}, created_ids=[]),
    )  # fmt: skip


async def test_an_object_that_does_not_hash_to_its_address_is_never_stored() -> None:
    org, row = uuid4(), uuid4()
    store = _Store()
    key = f"uploads/{uuid4()}/{row}/a.pdf"
    run = _object_run(org, {"f" * 64: [_ref(str(row), key)]}, store)
    member = SimpleNamespace(key="f" * 64, stream=io.BytesIO(b"abc"))
    with pytest.raises(objects.ObjectIntegrityError):
        await objects.store_object(run, member)  # type: ignore[arg-type]
    assert store.put == [] and run.state.counters == {}


async def test_job_fails_and_writes_no_file_when_an_object_is_corrupt(
    db_session: AsyncSession, world: World, target: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = objects._spool

    def corrupt(stream_: Any) -> Any:
        spool, _, size = real(stream_)
        return spool, "0" * 64, size

    monkeypatch.setattr(objects, "_spool", corrupt)
    sc = await build(db_session, world, target, extras=False)
    assert await sc.apply() == "failed"
    assert (await sc.job()).error_message == ia.MESSAGE_FAILED
    assert not [k for k in sc.store.objects if k.startswith(("uploads/", "avatars/"))]


async def test_object_refs_with_a_bad_row_id_and_finished_objects_are_ignored() -> None:
    org = uuid4()
    run = _object_run(org, {"f" * 64: [_ref("not-a-uuid", "uploads/x/y/z")]}, _Store())
    assert objects.destinations(run, run.refs_by_sha["f" * 64]) == []
    run.state.part(objects.PART).raw = 1  # a resumed run: this object is already stored
    member = SimpleNamespace(key="f" * 64, stream=io.BytesIO(b"abc"))
    await objects.store_object(run, member)  # type: ignore[arg-type]
    assert run.state.counters == {}


async def test_a_citation_to_a_chunk_of_another_organization_is_dangling(
    db_session: AsyncSession, world: World
) -> None:
    tables = T
    cit, chunk = tables["citations"], tables["document_chunks"]
    factory = async_sessionmaker_for(db_session)
    run: Any = SimpleNamespace(
        env=SimpleNamespace(tables=tables), new_org=world.org_a, tenant_session=factory
    )
    docs = tables["documents"]
    owner = select(docs.c.organization_id).where(docs.c.id == chunk.c.document_id).scalar_subquery()
    await db_session.execute(update(chunk).values(organization_id=owner))  # as imported rows are
    await db_session.commit()
    clean = verify.Verification()
    await verify._citations(run, clean)
    assert clean.ok and clean.checked["citations_dangling"] == 0
    foreign = (
        await db_session.execute(select(chunk.c.id).where(chunk.c.organization_id == world.org_b))
    ).scalar_one()
    await db_session.execute(update(cit).values(chunk_id=foreign))
    await db_session.commit()
    bad = verify.Verification()
    await verify._citations(run, bad)
    assert bad.failures == ["citations"] and bad.checked["citations_dangling"] >= 1


def async_sessionmaker_for(db: AsyncSession) -> Any:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    return async_sessionmaker(bind=db.bind, expire_on_commit=False)


async def test_stream_ignores_members_that_are_not_importable_tables() -> None:
    schema = load_target_schema()
    reader = SimpleNamespace(
        manifest=SimpleNamespace(
            file_map=lambda: {"p": SimpleNamespace(alembic_revision="bogus-rev")},
            alembic_head="bogus-rev",
        )
    )

    def member(name: str) -> Any:
        return SimpleNamespace(key=name, path="p")

    for name in ("__object_refs__", "no_such_table", "billing_plans"):
        assert stream.normalizer_for(member(name), reader, T, schema.chain) is None  # type: ignore[arg-type]
    assert stream.normalizer_for(member("documents"), reader, T, schema.chain) is None  # type: ignore[arg-type]


async def test_prepare_stops_at_the_references_or_reads_to_the_end(
    db_session: AsyncSession, world: World
) -> None:
    data = await export_world(db_session, world, objects=False)
    chain = load_target_schema().chain

    async def read(raw: bytes, needs_refs: bool) -> stream.Prepared:
        reader = ArchiveReader(io.BytesIO(raw), PASSPHRASE, fast_limits())
        reader.verify()
        return await stream.prepare(reader, T, chain, fast_limits(), needs_refs=needs_refs)

    found = await read(data, True)  # stops at the references table
    assert found.refs == [] and len(found.users) == 2 and found.organization["name"] == "A"
    without = rewrite_archive(data, edit=lambda tables: tables.pop("organization_members"))
    partial = await read(without, False)  # one wanted table never comes: reads to the end
    assert partial.members == [] and len(partial.users) == 2


async def test_external_file_references_are_not_carried_over(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    def forge(tables: dict[str, list[dict[str, Any]]]) -> None:
        for row in tables["documents"]:
            if row["id"] == str(world.doc_a2):
                row["storage_object_key"] = "https://evil.example/file.pdf"

    sc = await build(db_session, world, target, edit=forge)
    assert await sc.apply() == "completed"
    org = await imported(sc)
    docs = {r["id"]: r for r in await sc.rows("documents", organization_id=org)}
    marked = docs[world.doc_a2]
    assert marked["storage_object_key"] == f"uploads/{org}/imported-unavailable/{world.doc_a2}"
    assert marked["status"] == "failed" and marked["error_message"] == keys.UNAVAILABLE_MESSAGE
    assert docs[world.doc_a1]["status"] == "indexed"
    assert not [k for k in sc.store.objects if "evil.example" in k or "imported-unavailable" in k]
    result = (await sc.job()).progress_json["result"]
    assert result["documents_unavailable"] == 1
    assert "documents_unavailable" in result["follow_ups"]
    # a failed document is not queued for re-embedding
    assert {c[1][0] for c in sc.recorder.enqueued} == {str(world.doc_a1), str(world.doc_a_missing)}


def test_placeholder_key_is_built_from_the_remapped_row_id() -> None:
    org, old = uuid4(), uuid4()
    ids = IdMapper("remap", org, {})
    ctx = TransformContext(
        new_org=org, ids=ids, fallback_user=uuid4(), bucket="b",
        remapped_tables=frozenset({"documents", "document_chunks", "collections"}),
    )  # fmt: skip
    transformer = TableTransformer(T["documents"], get_entry("documents"), ctx)
    raw = {"storage_object_key": "elsewhere/odd", "id": str(old), "filename": "f", "status": "x"}
    out = transformer.transform([raw])
    row = out.rows[0]
    expected = uuid5(org, str(old))
    assert row["id"] == expected
    assert row["storage_object_key"] == f"uploads/{org}/imported-unavailable/{expected}"
    assert out.unavailable_files == 1 and row["status"] == "failed"


async def test_tables_are_closed_even_when_the_stream_has_nothing_after_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.domains.portability.services.apply import pipeline

    members = iter([SimpleNamespace(kind="table", key="not_a_transformer"), None])
    closed: list[bool] = []

    async def next_member() -> Any:
        return next(members)

    async def close() -> None:
        return None

    async def finish(run: Any) -> None:
        closed.append(True)

    monkeypatch.setattr(pipeline, "_finish_tables", finish)
    run: Any = SimpleNamespace(
        plan=SimpleNamespace(embedding=SimpleNamespace(decision="re_embed")),
        walk=SimpleNamespace(next_member=next_member, close=close),
        transformers={},
    )
    await pipeline.load_archive(run)
    assert closed == [True]
