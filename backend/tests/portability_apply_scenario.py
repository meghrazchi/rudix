"""Scenario builder of the apply tests: real export, second database, fakes (R17-07)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import import_apply as ia
from app.core.config import settings
from app.db.base import Base
from app.domains.portability.services.apply.options import ApplyOptions
from tests.portability_apply_support import (
    ApplyStore,
    FakeGraph,
    Recorder,
    apply_env,
    export_world,
    job_row,
    new_operator,
    seed_extras,
    validated_job,
)
from tests.portability_archive_support import PASSPHRASE
from tests.portability_export_support import FakeNeo4j, World, seed_world
from tests.portability_import_support import rewrite_archive, target_db

T = Base.metadata.tables


@pytest.fixture(autouse=True)
def _small_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "portability_upload_min_part_bytes", 1)


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    return await seed_world(db_session)


@pytest.fixture
async def target(sqlite_template_db: Path, tmp_path: Path) -> AsyncIterator[AsyncSession]:
    async for session in target_db(sqlite_template_db, tmp_path):
        yield session


@dataclass
class Scenario:
    source: AsyncSession
    world: World
    target: AsyncSession
    store: ApplyStore = field(default_factory=ApplyStore)
    recorder: Recorder = field(default_factory=Recorder)
    graph: FakeGraph | None = None
    operator: UUID = field(default_factory=uuid4)
    job_id: UUID = field(default_factory=uuid4)
    extras: dict[str, Any] = field(default_factory=dict)
    outcome: str = ""

    def env(self, **overrides: Any) -> Any:
        return apply_env(self.target, self.store, self.recorder, self.graph, **overrides)

    async def apply(self, **overrides: Any) -> str:
        self.outcome = await ia.run_apply_job(
            organization_id=self.operator,
            job_id=self.job_id,
            passphrase=PASSPHRASE,
            env=self.env(**overrides),
        )
        return self.outcome

    async def job(self) -> Any:
        return await job_row(self.target, self.job_id)

    async def org(self) -> UUID:
        job = await self.job()
        assert job.target_organization_id is not None
        return UUID(str(job.target_organization_id))

    async def count(self, table: str, **where: Any) -> int:
        stmt = select(func.count()).select_from(T[table])
        for key, value in where.items():
            stmt = stmt.where(T[table].c[key] == value)
        self.target.expire_all()
        return int((await self.target.execute(stmt)).scalar_one())

    async def rows(self, table: str, **where: Any) -> list[Any]:
        stmt = select(T[table])
        for key, value in where.items():
            stmt = stmt.where(T[table].c[key] == value)
        self.target.expire_all()
        return list((await self.target.execute(stmt)).mappings().all())


async def build(
    source: AsyncSession,
    world: World,
    target: AsyncSession,
    *,
    vectors: bool = False,
    graph: bool = False,
    options: ApplyOptions | None = None,
    extras: bool = True,
    edit: Any = None,
    prepare_target: Any = None,
    points: list[Any] | None = None,
    objects: bool = True,
) -> Scenario:
    sc = Scenario(source, world, target)
    if extras:
        sc.extras = await seed_extras(source, world)
    if vectors and points is None:
        org = str(world.org_a)
        points = [
            (
                f"p{i}",
                [0.1 * i, 0.2],
                {
                    "organization_id": org,
                    "document_id": str(world.doc_a1),
                    "chunk_id": str(chunk),
                    "chunk_index": i,
                    "index_version": "v1",
                    "user_id": str(world.user_shared),
                },
            )
            for i, chunk in enumerate(world.chunk_ids_a)
        ]
        points.append(("alien", [9.0, 9.0], {"organization_id": org, "chunk_id": str(uuid4())}))
    nodes = None
    if graph:
        doc, chunk = str(world.doc_a1), str(world.chunk_ids_a[0])
        nodes = FakeNeo4j(
            [
                {"id": "1", "labels": ["Document"], "properties": {
                    "organization_id": str(world.org_a), "document_id": doc}},
                {"id": "2", "labels": ["Chunk"], "properties": {
                    "organization_id": str(world.org_a), "chunk_id": chunk,
                    "source_document_id": doc}},
                {"id": "3", "labels": ["Mystery"], "properties": {"x": 1}},
            ],
            [
                {"id": "r1", "type": "HAS_CHUNK", "start_id": "1", "end_id": "2",
                 "properties": {"relation_id": "rel-1"}},
                {"id": "r2", "type": "NEXT", "start_id": "1", "end_id": "2", "properties": {}},
                {"id": "r3", "type": "BAD TYPE", "start_id": "1", "end_id": "2", "properties": {}},
            ],
        )  # fmt: skip
    data = await export_world(
        source, world, vectors=points if (vectors or points) else None, graph=nodes, objects=objects
    )
    if edit is not None:
        data = rewrite_archive(data, edit=edit)
    sc.operator = await new_operator(target)
    if prepare_target is not None:
        await prepare_target(sc)
    if graph:
        sc.graph = FakeGraph(deletable=3)
    sc.job_id = await validated_job(target, sc.store, data, sc.operator, options=options)
    return sc


async def imported(sc: Scenario) -> UUID:
    job = await sc.job()
    assert sc.outcome == "completed", (sc.outcome, job.error_message, job.validation_errors_json)
    return await sc.org()


async def source_users(sc: Scenario) -> list[Any]:
    return list((await sc.source.execute(select(T["users"]))).mappings().all())
