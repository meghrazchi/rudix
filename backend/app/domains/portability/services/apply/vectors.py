"""Archived vectors, reused when the plan says so (R17-07, decision D14).

Points go into the target's active generation (the organization's own, else the platform
one). The payload carries the NEW organization, document, chunk, and user ids, the point id is
rebuilt the way ingestion builds it, and ``document_chunks.qdrant_point_id`` is set. A point
whose chunk was not imported is skipped. When the plan says ``re_embed`` nothing here runs.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid5

from qdrant_client.http.models import PointStruct
from sqlalchemy import bindparam, select, update

from app.domains.documents.services.qdrant_service import QdrantService
from app.domains.portability.archive import ArchiveMember
from app.domains.portability.services.apply.env import Run
from app.domains.portability.services.apply.ids import parse_uuid

PART = "vectors"


class VectorStoreUnavailable(Exception):
    """The plan reuses vectors but this worker has no vector store client."""


VECTOR_BATCH = 256


def rewrite_payload(run: Run, payload: dict[str, Any]) -> dict[str, Any]:
    out = dict(payload)
    out["organization_id"] = str(run.new_org)
    for key in ("document_id", "chunk_id", "parent_chunk_id"):
        old = parse_uuid(out.get(key))
        if old is not None:
            out[key] = str(run.ids.row_id(old))
    old_user = parse_uuid(out.get("user_id"))
    if old_user is not None:
        mapped = run.ids.user_id(old_user)
        out["user_id"] = str(mapped or run.identity.fallback_user)
    return out


def point_id(run: Run, payload: dict[str, Any], archived_id: Any) -> str:
    document = parse_uuid(payload.get("document_id"))
    index = payload.get("chunk_index")
    version = payload.get("index_version")
    if document is not None and isinstance(index, int) and isinstance(version, str):
        return QdrantService.build_point_id(
            document_id=document, chunk_index=index, index_version=version
        )
    return str(uuid5(run.new_org, str(archived_id)))


async def _existing(run: Run, ids: list[UUID]) -> set[UUID]:
    chunks = run.env.tables["document_chunks"]
    async with run.tenant_session() as session:
        rows = await session.execute(
            select(chunks.c.id).where(chunks.c.id.in_(ids), chunks.c.organization_id == run.new_org)
        )
        return {r[0] for r in rows}


async def load_vectors(run: Run, member: ArchiveMember) -> None:
    env = run.env
    if env.upsert_points is None or env.vector_collections is None:
        raise VectorStoreUnavailable
    collections = await env.vector_collections(run.new_org)
    part = run.state.part(PART)
    seen = 0
    async for batch in run.walk.batches(member, VECTOR_BATCH):
        seen += len(batch)
        if seen <= part.raw:
            continue  # pragma: no cover - defensive/resume path
        prepared: list[tuple[UUID, str, Any, dict[str, Any]]] = []
        for row in batch:
            payload = rewrite_payload(run, dict(row.get("payload") or {}))
            chunk = parse_uuid(payload.get("chunk_id"))
            if chunk is not None:
                prepared.append(
                    (chunk, point_id(run, payload, row.get("id")), row["vector"], payload)
                )
        present = await _existing(run, [c for c, *_ in prepared])
        kept = [item for item in prepared if item[0] in present]
        points = [PointStruct(id=pid, vector=vec, payload=pl) for _, pid, vec, pl in kept]
        for collection in collections:
            await env.upsert_points(collection, points)
        await _set_point_ids(run, [(c, pid) for c, pid, *_ in kept])
        part.raw = seen
        run.state.add("vectors", len(kept))
        run.state.add("vectors_skipped", len(batch) - len(kept))
        await run.control.batch_done(run.state)
    part.done = True


async def _set_point_ids(run: Run, pairs: list[tuple[UUID, str]]) -> None:
    if not pairs:
        return
    chunks = run.env.tables["document_chunks"]
    stmt = (
        update(chunks)
        .where(chunks.c.id == bindparam("b_id"))
        .values(qdrant_point_id=bindparam("b_point"))
    )
    async with run.tenant_session() as session:
        await session.execute(stmt, [{"b_id": c, "b_point": p} for c, p in pairs])
        await session.commit()
