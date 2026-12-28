"""Helpers for the import validation tests (R17-06): real exports, a second database."""

from __future__ import annotations

import io
import shutil
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.clients.clamav_client import ClamAVScanResponse
from app.db.base import Base
from app.domains.documents.services.malware_scan import MalwareScanService
from app.domains.portability.archive import ArchiveLimits
from app.domains.portability.archive.manifest import EmbeddingInfo
from app.domains.portability.services.export.options import ExportOptions
from app.domains.portability.services.export.progress import ProgressTracker
from app.domains.portability.services.export.runner import build_archive
from app.domains.portability.services.import_.compat import TargetSchema, load_target_schema
from app.domains.portability.services.import_.validator import ValidationDeps
from tests.conftest import _configure_sqlite_connection
from tests.portability_archive_support import PASSPHRASE, fast_limits
from tests.portability_export_support import FakeS3, MemorySink, World, make_deps

TARGET_EMBEDDING = EmbeddingInfo(model="test-model", vector_size=3, distance="Cosine")


class FakeClam:
    """A ClamAV client double: flags content that contains ``EICAR``."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.scanned: list[int] = []

    def scan_bytes(self, content: bytes) -> ClamAVScanResponse:
        self.scanned.append(len(content))
        if self.fail:
            raise RuntimeError("down")
        if b"EICAR" in content:
            return ClamAVScanResponse(status="infected", signature="Test.Sig")
        return ClamAVScanResponse(status="clean")


def scanner(client: FakeClam | None = None) -> MalwareScanService:
    return MalwareScanService(clamav_client=client or FakeClam())  # type: ignore[arg-type]


async def export_org(db_session: AsyncSession, world: World, org: Any = None) -> bytes:
    deps = make_deps(db_session, FakeS3(world.storage))
    buffer = io.BytesIO()
    await build_archive(
        buffer,
        PASSPHRASE,
        org or world.org_a,
        ExportOptions(include_vectors=False, include_graph=False),
        deps,
        ProgressTracker(MemorySink(), flush_every=1),
    )
    return buffer.getvalue()


async def target_db(template: Path, tmp: Path) -> AsyncIterator[AsyncSession]:
    """A fresh empty database with the full schema (a second instance)."""
    db_file = tmp / "target.db"
    shutil.copyfile(template, db_file)
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", poolclass=StaticPool)
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with factory() as session:
            yield session
    finally:
        await engine.dispose()


async def _no_embedding() -> EmbeddingInfo | None:
    return TARGET_EMBEDDING


def make_validation_deps(
    session: AsyncSession,
    *,
    limits: ArchiveLimits | None = None,
    schema: TargetSchema | None = None,
    scan: MalwareScanService | None = None,
    target_embedding: Callable[[], Any] = _no_embedding,
    stages: list[str] | None = None,
    checkpoints: list[str] | None = None,
) -> ValidationDeps:
    seen = stages if stages is not None else []
    tables = checkpoints if checkpoints is not None else []

    async def stage(name: str) -> None:
        seen.append(name)

    return ValidationDeps(
        tables=Base.metadata.tables,
        limits=limits or fast_limits(),
        schema=schema or load_target_schema(),
        session=session,
        stage=stage,
        checkpoint=tables.append,
        target_embedding=target_embedding,
        scanner_service=scan or scanner(),
    )


class FakeStore:
    """The boto3 calls of the upload service, backed by a dict (page size 2 to test paging)."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.fail_put = False

    def put_object(self, *, Bucket: str, Key: str, Body: bytes) -> None:
        if self.fail_put:
            raise ConnectionError("down")
        self.objects[Key] = bytes(Body)

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if Key not in self.objects:
            raise KeyError(Key)
        return {"ContentLength": len(self.objects[Key])}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        return {"Body": io.BytesIO(self.objects[Key])}

    def delete_object(self, *, Bucket: str, Key: str) -> None:
        self.objects.pop(Key, None)

    def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]:
        keys = sorted(k for k in self.objects if k.startswith(kwargs["Prefix"]))
        start = int(kwargs.get("ContinuationToken") or 0)
        page = keys[start : start + 2]
        more = start + 2 < len(keys)
        out: dict[str, Any] = {
            "Contents": [{"Key": k, "Size": len(self.objects[k])} for k in page],
            "IsTruncated": more,
        }
        if more:
            out["NextContinuationToken"] = str(start + 2)
        return out


def rewrite_archive(
    data: bytes,
    *,
    edit: Callable[[dict[str, list[dict[str, Any]]]], None] | None = None,
    revisions: dict[str, str] | None = None,
    extra_objects: list[bytes] | None = None,
    vectors: list[dict[str, Any]] | None = None,
    **meta: Any,
) -> bytes:
    """Read an archive and write it again with edited rows, revisions, or manifest fields."""
    from app.domains.portability.archive import ArchiveReader, ArchiveWriter, Report
    from app.domains.portability.archive.manifest import ManifestMeta

    reader = ArchiveReader(io.BytesIO(data), PASSPHRASE, fast_limits())
    manifest = reader.verify()
    tables: dict[str, list[dict[str, Any]]] = {}
    revs: dict[str, str | None] = {}
    objects: list[bytes] = []
    for member in reader.walk():
        if member.kind == "table":
            from app.domains.portability.archive.encoding import iter_ndjson

            tables[member.key] = list(iter_ndjson(member.stream, 8 * 1024 * 1024))
            revs[member.key] = manifest.file_map()[member.path].alembic_revision
        elif member.kind == "object":
            objects.append(member.stream.read())
    if edit is not None:
        edit(tables)
    sink = io.BytesIO()
    with ArchiveWriter(sink, PASSPHRASE, fast_limits()) as writer:
        for name, rows in tables.items():
            override = (revisions or {}).get(name)
            writer.add_table(name, rows, alembic_revision=override or revs.get(name))
        for blob in [*objects, *(extra_objects or [])]:
            writer.add_object([blob])
        if vectors is not None:
            writer.add_vectors("legacy", vectors)
        values = {**{k: getattr(manifest, k) for k in ManifestMeta.model_fields}, **meta}
        writer.finish(ManifestMeta(**values), Report())
    return sink.getvalue()
