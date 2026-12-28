"""Helpers of the R17-11 portability tests: dump an archive, export/import a seeded org."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from app.domains.portability.archive import ArchiveReader
from app.domains.portability.archive.encoding import iter_ndjson
from app.domains.portability.services.export.options import ExportOptions
from app.domains.portability.services.export.progress import ProgressTracker
from app.domains.portability.services.export.runner import build_archive
from tests.portability_archive_support import PASSPHRASE, fast_limits
from tests.portability_export_support import (
    FakeNeo4j,
    FakeQdrant,
    FakeS3,
    MemorySink,
    make_deps,
)
from tests.portability_generic_seed import Seeded


@dataclass
class Dump:
    """Everything an archive holds, decoded."""

    manifest: Any
    tables: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    objects: dict[str, bytes] = field(default_factory=dict)
    members: dict[str, bytes] = field(default_factory=dict)
    vectors: list[dict[str, Any]] = field(default_factory=list)
    nodes: list[dict[str, Any]] = field(default_factory=list)


def dump_archive(data: bytes, passphrase: str = PASSPHRASE) -> Dump:
    """Decrypt and decode every member (raw bytes kept for scanning)."""
    reader = ArchiveReader(io.BytesIO(data), passphrase, fast_limits())
    dump = Dump(manifest=reader.verify())
    for member in reader.walk():
        raw = member.stream.read()
        dump.members[member.path] = raw
        if member.kind == "table":
            dump.tables[member.key] = list(iter_ndjson(io.BytesIO(raw), 8 * 1024 * 1024))
        elif member.kind == "object":
            dump.objects[member.key] = raw
        elif member.path.startswith("vectors/"):
            dump.vectors.extend(iter_ndjson(io.BytesIO(raw), 8 * 1024 * 1024))
        elif member.path == "graph/nodes.ndjson":
            dump.nodes.extend(iter_ndjson(io.BytesIO(raw), 8 * 1024 * 1024))
    return dump


async def export_archive(
    session: AsyncSession,
    org: UUID,
    storage: dict[str, bytes],
    *,
    vectors: list[Any] | None = None,
    graph: FakeNeo4j | None = None,
    passphrase: str = PASSPHRASE,
    batch_size: int = 2,
    **options: Any,
) -> bytes:
    deps = make_deps(
        session,
        FakeS3(storage),
        FakeQdrant(vectors) if vectors is not None else None,
        graph,
        batch_size=batch_size,
    )
    opts = ExportOptions(
        include_vectors=vectors is not None, include_graph=graph is not None, **options
    )
    buffer = io.BytesIO()
    await build_archive(
        buffer, passphrase, org, opts, deps, ProgressTracker(MemorySink(), flush_every=1)
    )
    return buffer.getvalue()


async def attach_files(session: AsyncSession, seeded: Seeded) -> None:
    """Give the seeded documents and users real storage keys with content."""
    tables = Base.metadata.tables
    org = seeded.org
    user = seeded.first("users")["id"]
    for index, row in enumerate(seeded.rows["documents"]):
        key = f"uploads/{org}/{user}/seed-{index}.pdf"
        body = f"document body {org} {index}".encode()
        seeded.storage[key] = body
        await session.execute(
            update(tables["documents"])
            .where(tables["documents"].c.id == row["id"])
            .values(storage_object_key=key)
        )
        row["storage_object_key"] = key
    avatar = f"avatars/{user}/face.png"
    seeded.storage[avatar] = f"PNG-{user}".encode()
    await session.execute(
        update(tables["users"]).where(tables["users"].c.id == user).values(avatar_url=avatar)
    )
    await session.commit()


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def dump_objects(dump: Dump) -> list[str]:
    """Hashes of the stored objects of an archive (content addressed)."""
    return sorted(dump.objects)
