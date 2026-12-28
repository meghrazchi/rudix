"""Scale: export and import 2k documents and 20k chunks within a memory bound (R17-11).

Skipped unless ``RUDIX_RUN_SLOW_TESTS=1``. Records the numbers in
``docs/roadmap/V1_7_0_PORTABILITY_BASELINE.json``.
"""

from __future__ import annotations

import json
import os
import time
import tracemalloc
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from tests.portability_apply_scenario import Scenario
from tests.portability_apply_support import new_operator, validated_job
from tests.portability_generic_seed import copy_reference, seed_organization
from tests.portability_roundtrip_support import attach_files, export_archive

pytest_plugins = ["tests.portability_apply_scenario"]
T = Base.metadata.tables
DOCUMENTS = 2_000
CHUNKS = 20_000
PEAK_LIMIT_BYTES = 400 * 1024 * 1024
BASELINE = Path(__file__).resolve().parents[2] / "docs" / "roadmap"


async def _bulk(session: AsyncSession, org: object, seeded: object) -> None:
    doc = dict(seeded.first("documents"))  # type: ignore[attr-defined]
    chunk = dict(seeded.first("document_chunks"))  # type: ignore[attr-defined]
    user = seeded.first("users")["id"]  # type: ignore[attr-defined]
    docs = []
    for n in range(DOCUMENTS - 1):
        docs.append(
            {
                **doc,
                "id": uuid4(),
                "filename": f"bulk-{n}.pdf",
                "storage_object_key": f"uploads/{org}/{user}/bulk-{n}.pdf",
                "checksum": f"{n:064x}",
            }
        )
    await session.execute(insert(T["documents"]), docs)
    rows = []
    for n in range(CHUNKS - 1):
        target = docs[n % len(docs)]
        rows.append(
            {
                **chunk,
                "id": uuid4(),
                "document_id": target["id"],
                "chunk_index": 1000 + n,
                "text": f"chunk text {n} " * 8,
                "qdrant_point_id": f"bulk-{n}",
            }
        )
    for start in range(0, len(rows), 2000):
        await session.execute(insert(T["document_chunks"]), rows[start : start + 2000])
    await session.commit()


@pytest.mark.skipif(
    os.environ.get("RUDIX_RUN_SLOW_TESTS") != "1", reason="set RUDIX_RUN_SLOW_TESTS=1"
)
@pytest.mark.slow
@pytest.mark.timeout(1800)
async def test_scale_export_and_import_within_memory_bound(
    db_session: AsyncSession, target: AsyncSession
) -> None:
    org = uuid4()
    seeded = await seed_organization(db_session, org, tag="scale")
    await attach_files(db_session, seeded)
    await _bulk(db_session, org, seeded)
    await copy_reference(target, seeded)

    tracemalloc.start()
    started = time.perf_counter()
    data = await export_archive(
        db_session, org, seeded.storage, include_objects=False, batch_size=1000
    )
    export_seconds = time.perf_counter() - started
    _, export_peak = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()

    sc = Scenario(db_session, None, target)  # type: ignore[arg-type]
    sc.operator = await new_operator(target)
    started = time.perf_counter()
    sc.job_id = await validated_job(target, sc.store, data, sc.operator)
    validate_seconds = time.perf_counter() - started
    started = time.perf_counter()
    assert await sc.apply() == "completed"
    apply_seconds = time.perf_counter() - started
    _, import_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    new_org = await sc.org()
    assert await sc.count("documents", organization_id=new_org) == DOCUMENTS
    assert await sc.count("document_chunks", organization_id=new_org) == CHUNKS
    result = {
        "documents": DOCUMENTS,
        "chunks": CHUNKS,
        "archive_bytes": len(data),
        "export_seconds": round(export_seconds, 1),
        "validate_seconds": round(validate_seconds, 1),
        "apply_seconds": round(apply_seconds, 1),
        "export_peak_mib": round(export_peak / 2**20, 1),
        "import_peak_mib": round(import_peak / 2**20, 1),
        "peak_limit_mib": PEAK_LIMIT_BYTES // 2**20,
        "database": "sqlite (test harness), fake object storage",
    }
    (BASELINE / "V1_7_0_PORTABILITY_BASELINE.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    assert export_peak < PEAK_LIMIT_BYTES
    assert import_peak < PEAK_LIMIT_BYTES
