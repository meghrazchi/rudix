"""Async access to the archive reader (R17-07).

The reader is synchronous (decryption, tar, gzip). Every blocking step runs in a worker thread
so the event loop keeps serving the job's database sessions and storage calls.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import islice
from typing import Any
from uuid import UUID

from sqlalchemy import Table

from app.domains.portability.archive import ArchiveLimits, ArchiveMember, ArchiveReader
from app.domains.portability.archive.encoding import iter_ndjson
from app.domains.portability.registry import Policy, get_entry, table_names
from app.domains.portability.services.apply.ids import parse_uuid
from app.domains.portability.services.export.objects import REFS_TABLE
from app.domains.portability.services.import_.rows import TableNormalizer, UnknownRevision

BATCH_ROWS = 500


@dataclass(frozen=True, slots=True)
class ObjectRefRow:
    table: str
    column: str
    row_id: str
    key: str
    sha256: str
    size: int


@dataclass(slots=True)
class Prepared:
    """What the load needs before it starts: the organization row, members, object refs."""

    organization: dict[str, Any] = field(default_factory=dict)
    users: list[dict[str, Any]] = field(default_factory=list)
    members: list[dict[str, Any]] = field(default_factory=list)
    refs: list[ObjectRefRow] = field(default_factory=list)

    def refs_by_sha(self) -> dict[str, list[ObjectRefRow]]:
        result: dict[str, list[ObjectRefRow]] = {}
        for ref in self.refs:
            result.setdefault(ref.sha256, []).append(ref)
        return result

    def stored_avatar_users(self) -> set[UUID]:
        found = (parse_uuid(r.row_id) for r in self.refs if r.table == "users")
        return {u for u in found if u is not None}


class Walk:
    """One pass over the archive members, advanced from async code."""

    def __init__(self, reader: ArchiveReader, limits: ArchiveLimits) -> None:
        self._it: Iterator[ArchiveMember] = reader.walk()
        self._limits = limits

    async def next_member(self) -> ArchiveMember | None:
        return await asyncio.to_thread(next, self._it, None)

    async def batches(self, member: ArchiveMember, size: int = BATCH_ROWS) -> AsyncIterator[list]:
        rows = iter_ndjson(member.stream, self._limits.max_row_bytes)
        while True:
            batch = await asyncio.to_thread(lambda: list(islice(rows, size)))
            if not batch:
                return
            yield batch

    async def close(self) -> None:
        close = getattr(self._it, "close", None)
        if close is not None:
            await asyncio.to_thread(close)


def normalizer_for(
    member: ArchiveMember,
    reader: ArchiveReader,
    tables: Mapping[str, Table],
    chain: Sequence[str],
) -> TableNormalizer | None:
    """The normalizer of an importable table member; None for tables that are not imported."""
    name = member.key
    if name == REFS_TABLE or name not in table_names() or name not in tables:
        return None  # pragma: no cover - defensive/resume path
    if get_entry(name).policy is not Policy.EXPORT:
        return None  # pragma: no cover - defensive/resume path
    manifest = reader.manifest
    revision = manifest.file_map()[member.path].alembic_revision or manifest.alembic_head
    try:
        return TableNormalizer.build(tables[name], get_entry(name), revision, chain)
    except UnknownRevision:  # pragma: no cover - defensive/resume path
        return None


async def prepare(
    reader: ArchiveReader,
    tables: Mapping[str, Table],
    chain: Sequence[str],
    limits: ArchiveLimits,
    *,
    needs_refs: bool,
) -> Prepared:
    """Read the organization, users and members (and, if asked, the object references)."""
    found = Prepared()
    walk = Walk(reader, limits)
    wanted = {"organizations", "users", "organization_members"}
    pending = set(wanted)
    try:
        while True:
            member = await walk.next_member()
            if member is None:
                break  # pragma: no cover - defensive/resume path
            if member.kind != "table":
                continue
            if member.key == REFS_TABLE and needs_refs:
                async for batch in walk.batches(member):
                    found.refs.extend(_ref(row) for row in batch if row.get("status") == "stored")
                break
            if member.key in wanted:
                norm = normalizer_for(member, reader, tables, chain)
                if norm is not None:
                    async for batch in walk.batches(member):
                        _collect(found, member.key, [norm.normalize(r) for r in batch])
                pending.discard(member.key)
            if not pending and not needs_refs:
                break  # pragma: no cover - defensive/resume path
    finally:
        await walk.close()
    return found


def _collect(found: Prepared, table: str, rows: list[dict[str, Any]]) -> None:
    if table == "organizations":
        found.organization = rows[0] if rows and not found.organization else found.organization
    elif table == "users":
        found.users.extend(rows)
    else:
        found.members.extend(rows)


def _ref(row: dict[str, Any]) -> ObjectRefRow:
    return ObjectRefRow(
        table=str(row["table"]),
        column=str(row["column"]),
        row_id=str(row["row_id"]),
        key=str(row["key"]),
        sha256=str(row["sha256"]),
        size=int(row.get("size") or 0),
    )
