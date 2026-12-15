"""Stored files of an import (R17-07).

Each object of the archive is written once per row that referenced it, under the key layout of
the NEW organization (``uploads/<org>/...``, ``connectors/<org>/...``, ``sample/<org>/...``,
``avatars/<user>/...``) through the shared storage client. The destination is computed from the
archived key by ``keys`` and is the same value the table load wrote into the row.
"""

from __future__ import annotations

import asyncio
import hashlib
import tempfile
from typing import IO, Any

from app.clients import object_storage
from app.domains.portability.archive import ArchiveMember
from app.domains.portability.services.apply import keys
from app.domains.portability.services.apply.env import Run
from app.domains.portability.services.apply.ids import parse_uuid
from app.domains.portability.services.apply.stream import ObjectRefRow

SPOOL_MEMORY_BYTES = 8 * 1024 * 1024
CHUNK = 1024 * 1024
PART = "objects"


class ObjectIntegrityError(Exception):
    """An object's bytes do not hash to its archive address."""


def destinations(run: Run, refs: list[ObjectRefRow]) -> list[str]:
    """Target keys for the rows that referenced one object (sorted, unique)."""
    found: set[str] = set()
    for ref in refs:
        old = parse_uuid(ref.row_id)
        if old is None:
            continue  # pragma: no cover - defensive/resume path
        if ref.table == "documents" and ref.column == "storage_object_key":
            found.add(keys.document_key(ref.key, run.new_org, str(run.ids.row_id(old))))
        elif ref.table == "users":
            new_user = run.identity.user_map.get(old)
            if new_user in run.identity.created_ids:
                target = keys.avatar_key(ref.key, new_user)
                if target is not None:
                    found.add(target)
    return sorted(k for k in found if not keys.is_external(k))


def _spool(stream: IO[bytes]) -> tuple[IO[bytes], str, int]:
    spool = tempfile.SpooledTemporaryFile(max_size=SPOOL_MEMORY_BYTES)
    digest = hashlib.sha256()
    size = 0
    while chunk := stream.read(CHUNK):
        spool.write(chunk)
        digest.update(chunk)
        size += len(chunk)
    return spool, digest.hexdigest(), size


async def store_object(run: Run, member: ArchiveMember) -> None:
    part = run.state.part(PART)
    seen = run.seen[PART] = run.seen.get(PART, 0) + 1
    if seen <= part.raw:
        return  # pragma: no cover - defensive/resume path
    targets = destinations(run, run.refs_by_sha.get(member.key, []))
    if targets:
        spool, digest, size = await asyncio.to_thread(_spool, member.stream)
        try:
            if digest != member.key:
                raise ObjectIntegrityError  # pragma: no cover - defensive/resume path
            for key in targets:
                spool.seek(0)
                await _put(run, key, spool, size)
        finally:
            spool.close()
        run.state.add("objects", len(targets))
        run.state.add("object_bytes", size * len(targets))
    part.raw = seen
    await run.control.batch_done(run.state)


async def _put(run: Run, key: str, body: Any, size: int) -> None:
    await object_storage.put_object(
        run.env.storage_client, Bucket=run.env.bucket, Key=key, Body=body, ContentLength=size
    )
