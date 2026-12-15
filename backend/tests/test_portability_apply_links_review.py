"""Apply review (R17-07): rows are written only under imported parents; vectors follow chunks."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domains.documents.services.qdrant_service import QdrantService
from app.domains.portability.services.apply import links, tables
from app.domains.portability.services.apply.progress import ApplyState
from app.domains.portability.services.apply.transform import Patch
from app.domains.portability.services.import_.fk import ForeignKeySink
from tests.portability_apply_scenario import Scenario, T, build, imported
from tests.portability_apply_support import put
from tests.portability_export_support import World

pytest_plugins = ["tests.portability_apply_scenario"]


@pytest.fixture
def lenient_validation(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Let a forged archive past validation: the apply step must hold its own line."""
    monkeypatch.setattr(ForeignKeySink, "finish", lambda self: None)
    yield


class Victim:
    """Rows of another organization that already live on the target."""

    org, document, session, user = uuid4(), uuid4(), uuid4(), uuid4()

    async def __call__(self, sc: Scenario) -> None:
        await put(sc.target, "organizations", id=self.org, name="Victim", slug="victim-x")
        await put(sc.target, "documents", id=self.document, organization_id=self.org,
                  filename="v.pdf", file_type="pdf", storage_bucket="b", storage_object_key="k",
                  status="indexed")  # fmt: skip
        await put(sc.target, "users", id=self.user, email="victim@example.com",
                  external_auth_id="ext-victim", organization_id=self.org)  # fmt: skip
        await put(sc.target, "chat_sessions", id=self.session, organization_id=self.org,
                  user_id=self.user, title="victim chat")  # fmt: skip
        await sc.target.commit()


async def test_children_of_another_organizations_rows_are_not_imported(
    db_session: AsyncSession, world: World, target: AsyncSession, lenient_validation: None
) -> None:
    victim = Victim()
    chunk = str(world.chunk_ids_a[0])

    def forge(tables: dict[str, list[dict[str, Any]]]) -> None:
        for row in tables["document_chunks"]:
            if row["id"] == chunk:
                row["document_id"] = str(victim.document)
        for row in tables["chat_messages"][:1]:
            row["chat_session_id"] = str(victim.session)
        for row in tables["documents"]:
            if row["id"] == str(world.doc_a2):
                row["duplicate_of_document_id"] = str(victim.document)  # a deferred column

    sc = await build(db_session, world, target, edit=forge, prepare_target=victim)
    assert await sc.apply() == "completed"
    org = await imported(sc)
    assert chunk not in {str(r["id"]) for r in await sc.rows("document_chunks")}
    assert await sc.count("document_chunks", organization_id=org) == 1
    assert await sc.count("chat_messages", chat_session_id=victim.session) == 0
    dup = (await sc.rows("documents", id=world.doc_a2))[0]
    assert dup["duplicate_of_document_id"] is None  # the patch was refused
    mine = (await sc.rows("documents", id=victim.document))[0]
    assert mine["organization_id"] == victim.org and mine["duplicate_of_document_id"] is None
    assert (await sc.job()).progress_json["result"]["rows_skipped_unlinked"] >= 3
    assert await sc.count("document_chunks", document_id=victim.document) == 0


async def test_a_colliding_document_id_never_overwrites_the_other_organization(
    db_session: AsyncSession, world: World, target: AsyncSession, lenient_validation: None
) -> None:
    victim = Victim()

    def forge(tables: dict[str, list[dict[str, Any]]]) -> None:
        for row in tables["documents"]:
            if row["id"] == str(world.doc_a2):
                row["id"] = str(victim.document)

    sc = await build(db_session, world, target, edit=forge, prepare_target=victim)
    assert await sc.apply() == "completed"  # the plan remaps ids that are taken
    row = (await sc.rows("documents", id=victim.document))[0]
    assert row["organization_id"] == victim.org and row["filename"] == "v.pdf"
    assert await sc.count("documents", organization_id=await sc.org()) == 3


class _Control:
    async def batch_done(self, state: ApplyState, *, rows: int = 0) -> None:
        return None


class _Run:
    def __init__(self, db: AsyncSession, org: UUID) -> None:
        self.env = SimpleNamespace(tables=T)
        self.new_org = org
        self.state = ApplyState()
        self.patches: list[Patch] = []
        self.control = _Control()
        self._factory = async_sessionmaker(bind=db.bind, expire_on_commit=False)

    def tenant_session(self) -> AsyncSession:
        return self._factory()


async def test_deferred_patches_stay_inside_the_organization(
    db_session: AsyncSession, world: World
) -> None:
    run: Any = _Run(db_session, world.org_b)
    others = [r for r in await _docs(db_session) if r["organization_id"] == world.org_b]
    column = "duplicate_of_document_id"
    run.patches = [
        Patch("documents", world.doc_a1, column, others[0]["id"]),  # a row of org A: refused
        Patch("documents", others[0]["id"], column, world.doc_a1),  # parent of org A: refused
    ]
    await tables.apply_patches(run)
    docs = {r["id"]: r for r in await _docs(db_session)}
    assert docs[world.doc_a1][column] is None and docs[others[0]["id"]][column] is None
    assert run.state.counters["fk_skipped"] == 1 and run.patches == []
    assert "patches" in run.state.steps_done


async def _docs(db: AsyncSession) -> list[Any]:
    return list((await db.execute(select(T["documents"]))).mappings().all())


async def test_keep_linked_handles_nulls_empty_batches_and_text_ids(
    db_session: AsyncSession, world: World
) -> None:
    run: Any = _Run(db_session, world.org_a)
    assert await links.keep_linked(run, "citations", [], frozenset()) == []
    nulls = [{"id": uuid4(), "chunk_id": None, "document_id": None, "chat_message_id": None}]
    assert await links.keep_linked(run, "citations", nulls, frozenset()) == nulls
    assert run.state.counters.get("fk_skipped", 0) == 0
    good = {"id": uuid4(), "document_id": str(world.doc_a1), "chat_message_id": None}
    bad = {"id": uuid4(), "document_id": str(uuid4()), "chat_message_id": None}
    assert await links.keep_linked(run, "citations", [good, bad], frozenset()) == [good]
    assert run.state.counters["fk_skipped"] == 1
    # another organization's document is not a parent for this one
    other: Any = _Run(db_session, world.org_b)
    assert await links.keep_linked(other, "citations", [good], frozenset()) == []
    # instance tables (the connector provider) and users are checked elsewhere
    assert {x.parent for x in links.links_for(T, "connector_connections")}.isdisjoint(
        {"connector_providers", "users"}
    )
    assert {x.parent for x in links.links_for(T, "documents")}.isdisjoint(
        {"users", "organizations"}
    )


async def test_vectors_follow_the_imported_chunk_not_the_archive_payload(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    org_a, victim_doc = str(world.org_a), str(uuid4())
    c0, c1 = world.chunk_ids_a
    base = {"organization_id": org_a, "user_id": str(world.user_shared)}
    points = [
        ("forged-doc", [0.1, 0.2], {**base, "chunk_id": str(c0), "document_id": victim_doc,
                                    "chunk_index": 0, "index_version": "v1"}),
        ("forged-index", [0.3, 0.4], {**base, "chunk_id": str(c0), "chunk_index": 9}),
        ("forged-version", [0.5, 0.6], {**base, "chunk_id": str(c0), "index_version": "zz"}),
        ("clean", [0.7, 0.8], {**base, "chunk_id": str(c1)}),  # carries no ids of its own
    ]  # fmt: skip
    sc = await build(db_session, world, target, points=points, vectors=True)
    assert await sc.apply() == "completed"
    org = await imported(sc)
    [(collection, sent)] = sc.recorder.upserts
    assert collection == "col-a" and len(sent) == 1
    point = sent[0]
    expected = QdrantService.build_point_id(
        document_id=world.doc_a1, chunk_index=1, index_version="v1"
    )
    assert point.id == expected
    assert point.payload["organization_id"] == str(org)
    assert point.payload["document_id"] == str(world.doc_a1)
    assert point.payload["chunk_index"] == 1 and point.payload["index_version"] == "v1"
    chunks = {r["id"]: r for r in await sc.rows("document_chunks", organization_id=org)}
    assert chunks[c0]["qdrant_point_id"] is None  # nothing was written for the forged points
    assert chunks[c1]["qdrant_point_id"] == expected
    job = await sc.job()
    assert job.checkpoint_json["counters"]["vectors_mismatch"] == 3
    assert job.progress_json["result"]["vectors"] == 1
