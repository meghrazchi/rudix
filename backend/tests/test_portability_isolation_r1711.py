"""Isolation and secret-leak guarantees of export and import over all tables (R17-11)."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from app.domains.portability.registry import RuleKind, exported_tables, get_entry
from tests.portability_apply_scenario import Scenario
from tests.portability_apply_support import new_operator, validated_job
from tests.portability_export_support import FakeNeo4j
from tests.portability_generic_seed import (
    SECRET_KINDS,
    SENTINEL,
    Seeded,
    copy_reference,
    seed_organization,
)
from tests.portability_import_support import rewrite_archive
from tests.portability_roundtrip_support import attach_files, dump_archive, export_archive

pytest_plugins = ["tests.portability_apply_scenario"]
T = Base.metadata.tables
pytestmark = pytest.mark.isolation


class OrgScopedNeo4j(FakeNeo4j):
    """A graph that honours the ``$org`` parameter like Neo4j does."""

    def session(self, **kwargs: Any) -> Any:
        outer = super().session(**kwargs)
        driver = self

        class Scoped:
            async def __aenter__(self) -> Scoped:
                return self

            async def __aexit__(self, *_: object) -> None:
                return None

            async def run(self, query: str, params: dict[str, Any]) -> Any:
                result = await outer.run(query, params)
                rows = await result.data()

                class Rows:
                    async def data(self) -> list[dict[str, Any]]:
                        return [r for r in rows if r["org"] == params["org"]]

                driver.scoped_queries.append(query)
                return Rows()

        return Scoped()

    scoped_queries: list[str]


def _uuid_values(seeded: Seeded) -> set[str]:
    found: set[str] = set()
    for rows in seeded.rows.values():
        for row in rows:
            found.update(str(v) for v in row.values() if isinstance(v, UUID))
    return found


async def _two_orgs(session: AsyncSession) -> tuple[Seeded, Seeded]:
    org_a, org_b = uuid4(), uuid4()
    seeded_a = await seed_organization(session, org_a, tag="orga")
    seeded_b = await seed_organization(session, org_b, tag="orgb")
    shared = seeded_a.first("users")["id"]  # a user of A that also belongs to B
    member = dict(seeded_b.first("organization_members"))
    member.update(id=uuid4(), user_id=shared, organization_id=org_b)
    await session.execute(insert(T["organization_members"]).values(**member))
    await session.commit()
    for seeded in (seeded_a, seeded_b):
        await attach_files(session, seeded)
    return seeded_a, seeded_b


async def test_export_never_contains_another_organization(db_session: AsyncSession) -> None:
    a, b = await _two_orgs(db_session)
    storage = {**a.storage, **b.storage}
    vectors = [
        (f"pa{i}", [0.1, 0.2], {"organization_id": str(o), "chunk_id": str(uuid4())})
        for i, o in enumerate([a.org, b.org, a.org, b.org])
    ]
    nodes = [
        {"id": f"n{i}", "org": str(o), "labels": ["Doc"], "properties": {"i": i}}
        for i, o in enumerate([a.org, b.org])
    ]
    graph = OrgScopedNeo4j(nodes, [])
    graph.scoped_queries = []
    data = await export_archive(db_session, a.org, storage, vectors=vectors, graph=graph)
    dump = dump_archive(data)
    assert {v["payload"]["organization_id"] for v in dump.vectors} == {str(a.org)}
    assert len(dump.vectors) == 2
    assert [n["id"] for n in dump.nodes] == ["n0"]
    assert all("organization_id = $org" in q for q in graph.scoped_queries)
    for table in exported_tables():
        for row in dump.tables[table]:
            assert row.get("organization_id") in (None, str(a.org)), table
    foreign = _uuid_values(b) - _uuid_values(a)
    shared = a.first("users")["id"]
    assert str(shared) not in foreign
    blob = b"\n".join(dump.members.values())
    leaked = [value for value in foreign if value.encode() in blob]
    assert not leaked
    assert not any(content in dump.objects.values() for content in b.storage.values())
    assert set(dump.objects.values()) >= set(a.storage.values())


async def test_secrets_never_reach_the_archive(db_session: AsyncSession) -> None:
    org = uuid4()
    seeded = await seed_organization(db_session, org, tag="sec", secrets=True)
    await attach_files(db_session, seeded)
    ruled = {
        (t, c)
        for t in exported_tables()
        for c in T[t].columns.keys()
        if get_entry(t).rule_for(c).kind in SECRET_KINDS
    }
    assert len(seeded.sentinels) >= 30
    assert set(seeded.sentinels) <= ruled
    dump = dump_archive(await export_archive(db_session, org, seeded.storage))
    for path, raw in dump.members.items():
        assert SENTINEL.encode() not in raw, path
    sentinel_texts = list(seeded.sentinels.values())
    assert not [
        s for s in sentinel_texts if any(s.encode() in raw for raw in dump.members.values())
    ]
    redacted = [
        (t, c) for (t, c) in seeded.sentinels if get_entry(t).rule_for(c).kind is RuleKind.REDACT
    ]
    assert redacted


async def _row_counts(session: AsyncSession, org: UUID) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name, table in T.items():
        if "organization_id" in table.columns:
            stmt = select(func.count()).select_from(table).where(table.c.organization_id == org)
            counts[name] = int((await session.execute(stmt)).scalar_one())
    return counts


async def test_forged_archive_lands_only_in_the_target(
    db_session: AsyncSession, target: AsyncSession
) -> None:
    source = uuid4()
    seeded = await seed_organization(db_session, source, tag="src")
    await attach_files(db_session, seeded)
    data = await export_archive(db_session, source, seeded.storage)
    victim = uuid4()
    await copy_reference(target, seeded)
    vseed = await seed_organization(target, victim, tag="vic")
    await attach_files(target, vseed)
    before = await _row_counts(target, victim)
    victim_key = vseed.rows["documents"][0]["storage_object_key"]

    def forge(tables: dict[str, list[dict[str, Any]]]) -> None:
        for name, rows in tables.items():
            for row in rows:
                if "organization_id" in row:
                    row["organization_id"] = str(victim)
                if name == "organizations":
                    row["id"] = str(victim)
                if name == "documents":
                    row["storage_object_key"] = victim_key

    sc = Scenario(db_session, None, target)  # type: ignore[arg-type]
    sc.store.objects.update(vseed.storage)
    victim_bytes = dict(vseed.storage)
    sc.operator = await new_operator(target)
    forged = rewrite_archive(data, edit=forge)
    sc.job_id = await validated_job(target, sc.store, forged, sc.operator)
    outcome = await sc.apply()
    job = await sc.job()
    assert outcome == "completed", (job.error_message, job.validation_errors_json)
    new_org = await sc.org()
    assert new_org not in (victim, source)
    assert await _row_counts(target, victim) == before
    for name, table in T.items():
        if "organization_id" in table.columns:
            assert await sc.count(name, organization_id=source) == 0, name
    imported = await _row_counts(target, new_org)
    for name in exported_tables():
        if name in imported and name != "organizations":
            assert imported[name] == len(seeded.rows.get(name, [])), name
    for key, body in victim_bytes.items():
        assert sc.store.objects[key] == body
    written = {k for k in sc.store.objects if k not in victim_bytes}
    allowed = (f"uploads/{new_org}/", "avatars/", "portability/")
    stray = [k for k in written if not k.startswith(allowed)]
    assert not stray, stray
