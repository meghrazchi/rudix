"""Round trip over EVERY exported table: export, import, export again, compare (R17-11)."""

from __future__ import annotations

import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from app.domains.portability.registry import exported_tables, get_entry
from tests.portability_apply_scenario import Scenario
from tests.portability_apply_support import new_operator, validated_job
from tests.portability_generic_seed import copy_reference, seed_organization
from tests.portability_roundtrip_support import (
    Dump,
    attach_files,
    dump_archive,
    dump_objects,
    export_archive,
)

T = Base.metadata.tables
pytest_plugins = ["tests.portability_apply_scenario"]


# Columns that legitimately differ after an import (see the registry rules).
_ORG_COLUMNS = ("id", "name", "slug", "lifecycle_state", "created_at", "updated_at")


def _normalize(dump: Dump, org: UUID) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for table, rows in dump.tables.items():
        entry = get_entry(table) if table in exported_tables() else None
        forced = set(entry.status_override) if entry else set()
        ignore = forced | ({"storage_bucket"} if table == "documents" else set())
        if table == "organizations":
            ignore |= set(_ORG_COLUMNS)
        text = [
            json.dumps({k: v for k, v in r.items() if k not in ignore}, sort_keys=True)
            for r in rows
        ]
        out[table] = sorted(t.replace(str(org), "<ORG>") for t in text)
    return out


async def test_every_exported_table_survives_a_round_trip(
    db_session: AsyncSession, target: AsyncSession
) -> None:
    from uuid import uuid4

    org = uuid4()
    seeded = await seed_organization(db_session, org, tag="rt")
    await attach_files(db_session, seeded)
    first = dump_archive(await export_archive(db_session, org, seeded.storage))
    assert set(first.tables) == {*exported_tables(), "portability_object_refs"}
    empty = [t for t in exported_tables() if not first.tables[t]]
    assert not empty, empty

    await copy_reference(target, seeded)
    sc = Scenario(db_session, None, target)  # type: ignore[arg-type]
    sc.operator = await new_operator(target)
    data = await export_archive(db_session, org, seeded.storage)
    sc.job_id = await validated_job(target, sc.store, data, sc.operator)
    outcome = await sc.apply()
    job = await sc.job()
    assert outcome == "completed", (job.error_message, job.validation_errors_json)
    new_org = await sc.org()
    second = dump_archive(await export_archive(target, new_org, sc.store.objects))

    left, right = _normalize(first, org), _normalize(second, new_org)
    diff = {t: (left[t], right[t]) for t in left if left[t] != right[t]}
    assert not diff, {t: v for t, v in list(diff.items())[:3]}
    assert dump_objects(first) == dump_objects(second)
    await _citations_resolve(target, new_org)


async def _citations_resolve(target: AsyncSession, org: UUID) -> None:
    chunks = {r[0] for r in (await target.execute(select(T["document_chunks"].c.id))).all()}
    docs = {
        r[0]
        for r in (
            await target.execute(
                select(T["documents"].c.id).where(T["documents"].c.organization_id == org)
            )
        ).all()
    }
    cited = (
        await target.execute(select(T["citations"].c.chunk_id, T["citations"].c.document_id))
    ).all()
    assert cited
    assert all(chunk in chunks and doc in docs for chunk, doc in cited)
