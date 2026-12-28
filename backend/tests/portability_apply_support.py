"""Helpers for the import apply tests (R17-07, R17-08): real export, second database, fakes."""

from __future__ import annotations

import dataclasses
import hashlib
import io
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.portability import import_validate as iv
from app.core.config import settings
from app.db.base import Base
from app.domains.portability.services.apply.env import ApplyEnv
from app.domains.portability.services.apply.options import ApplyOptions, attach_options
from app.domains.portability.services.export.options import ExportOptions
from app.domains.portability.services.export.progress import ProgressTracker
from app.domains.portability.services.export.runner import build_archive
from app.domains.portability.services.import_ import upload
from app.domains.portability.services.import_.compat import load_target_schema
from app.models.organization import Organization
from app.models.portability import WorkspacePortabilityJob
from tests.portability_archive_support import PASSPHRASE, fast_limits
from tests.portability_export_support import (
    FakeNeo4j,
    FakeQdrant,
    FakeS3,
    MemorySink,
    World,
    make_deps,
)
from tests.portability_import_support import FakeStore

OPERATOR = ApplyOptions(audience="operator")


class ApplyStore(FakeStore):
    """``FakeStore`` that also takes file-like bodies (the apply step streams from a spool)."""

    def put_object(self, *, Bucket: str, Key: str, Body: Any, **_: Any) -> None:
        if self.fail_put:
            raise ConnectionError("down")
        self.objects[Key] = bytes(Body) if isinstance(Body, bytes | bytearray) else Body.read()


class Recorder:
    """Awaitable doubles that remember what they were called with."""

    def __init__(self) -> None:
        self.upserts: list[tuple[str, list[Any]]] = []
        self.deleted_points: list[tuple[str, UUID]] = []
        self.enqueued: list[tuple[Any, tuple[Any, ...], dict[str, Any]]] = []

    async def upsert(self, collection: str, points: list[Any]) -> None:
        self.upserts.append((collection, points))

    async def collections(self, org: UUID) -> list[str]:
        return ["col-a"]

    async def delete_points(self, collection: str, org: UUID) -> None:
        self.deleted_points.append((collection, org))

    async def enqueue(self, task: Any, *args: Any, **kwargs: Any) -> None:
        self.enqueued.append((task, args, kwargs))


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def consume(self) -> None:
        return None

    async def data(self) -> list[dict[str, Any]]:
        return self._rows


class _GraphSession:
    def __init__(self, driver: FakeGraph) -> None:
        self._driver = driver

    async def __aenter__(self) -> _GraphSession:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def run(self, query: str, params: dict[str, Any]) -> _Result:
        self._driver.queries.append((query, params))
        if "DETACH DELETE" in query:
            left = self._driver.deletable
            self._driver.deletable = 0
            return _Result([{"deleted": left}])
        return _Result([])


class FakeGraph:
    """The neo4j driver as the apply step uses it: records queries."""

    def __init__(self, deletable: int = 0) -> None:
        self.queries: list[tuple[str, dict[str, Any]]] = []
        self.deletable = deletable

    def session(self, **_: Any) -> _GraphSession:
        return _GraphSession(self)


def apply_env(
    target: AsyncSession,
    store: ApplyStore | None,
    recorder: Recorder | None = None,
    graph: FakeGraph | None = None,
    **overrides: Any,
) -> ApplyEnv:
    factory = async_sessionmaker(bind=target.bind, expire_on_commit=False)

    @asynccontextmanager
    async def read() -> Any:
        async with factory() as session:
            yield session

    rec = recorder or Recorder()
    values: dict[str, Any] = {
        "session_factory": factory,
        "read_factory": read,
        "storage_client": store,
        "limits": fast_limits(),
        "schema": load_target_schema(),
        "tables": Base.metadata.tables,
        "bucket": settings.object_storage_bucket,
        "upsert_points": rec.upsert,
        "vector_collections": rec.collections,
        "purge_collections": rec.collections,
        "delete_points": rec.delete_points,
        "graph_driver": graph,
        "enqueue": rec.enqueue,
        "bypass_check": lambda: True,
    }
    values.update(overrides)
    return ApplyEnv(**values)


def validation_env(target: AsyncSession, store: FakeStore | None) -> iv.ValidationEnv:
    factory = async_sessionmaker(bind=target.bind, expire_on_commit=False)

    @asynccontextmanager
    async def read() -> Any:
        async with factory() as session:
            yield session

    extra: dict[str, Any] = {}
    if "bypass_check" in {f.name for f in dataclasses.fields(iv.ValidationEnv)}:
        extra["bypass_check"] = lambda: True
    return iv.ValidationEnv(
        session_factory=factory,
        read_factory=read,
        storage_client=store,
        limits=fast_limits(),
        schema=load_target_schema(),
        **extra,
    )


async def export_world(
    source: AsyncSession,
    world: World,
    *,
    vectors: list[tuple[Any, Any, dict[str, Any]]] | None = None,
    graph: FakeNeo4j | None = None,
    objects: bool = True,
) -> bytes:
    deps = make_deps(
        source,
        FakeS3(world.storage),
        FakeQdrant(vectors) if vectors is not None else None,
        graph,
    )
    options = ExportOptions(
        include_vectors=vectors is not None,
        include_graph=graph is not None,
        include_objects=objects,
    )
    buffer = io.BytesIO()
    await build_archive(
        buffer, PASSPHRASE, world.org_a, options, deps, ProgressTracker(MemorySink(), flush_every=1)
    )
    return buffer.getvalue()


async def new_operator(target: AsyncSession) -> UUID:
    org = Organization(name="Operator", slug=f"op-{uuid4().hex[:6]}")
    target.add(org)
    await target.commit()
    return org.id


async def validated_job(
    target: AsyncSession,
    store: ApplyStore,
    data: bytes,
    operator: UUID,
    *,
    options: ApplyOptions | None = None,
    passphrase: str = PASSPHRASE,
) -> UUID:
    """Upload ``data`` and run the real validation; the job ends ``validated``."""
    job = await upload.create_import_job(
        target, organization_id=operator, user_id=None, total_size=len(data)
    )
    await target.commit()
    for offset in range(0, len(data), 4096):
        await upload.append_chunk(
            target, store, organization_id=operator, job_id=job.id, offset=offset,
            data=data[offset : offset + 4096],
        )  # fmt: skip
    await upload.finalize_upload(
        target, store, organization_id=operator, job_id=job.id, total_size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )  # fmt: skip
    await target.commit()
    outcome = await iv.run_validation_job(
        organization_id=operator,
        job_id=job.id,
        passphrase=passphrase,
        env=validation_env(target, store),
    )
    if outcome != "validated":
        failed = await job_row(target, job.id)
        raise AssertionError(
            (outcome, failed and failed.error_message, failed and failed.validation_errors_json)
        )
    row = await target.get(WorkspacePortabilityJob, job.id)
    assert row is not None
    await target.refresh(row)
    row.parameters_json = attach_options(row.parameters_json, options or OPERATOR)
    await target.commit()
    return job.id


async def job_row(target: AsyncSession, job_id: UUID) -> WorkspacePortabilityJob:
    target.expire_all()
    row = (
        await target.execute(
            select(WorkspacePortabilityJob).where(WorkspacePortabilityJob.id == job_id)
        )
    ).scalar_one()
    return row


async def put(session: AsyncSession, table: str, **values: Any) -> None:
    """Insert one row with Core (Python-side defaults apply)."""
    from sqlalchemy import insert

    await session.execute(insert(Base.metadata.tables[table]).values(**values))


async def seed_extras(session: AsyncSession, world: World) -> dict[str, Any]:
    """Rows of organization A that exercise overrides, skips, cycles and JSON references."""
    from datetime import UTC, datetime

    from app.domains.admin.services.feature_flag_service import _SETTINGS_ATTR
    from app.models.document import Document, DocumentChunk
    from app.models.enums import NotificationEventType
    from app.models.permissions import PermissionType

    org = world.org_a
    now = datetime.now(UTC)
    message = (
        await session.execute(
            select(Base.metadata.tables["chat_messages"].c.id)
            .join(
                Base.metadata.tables["chat_sessions"],
                Base.metadata.tables["chat_sessions"].c.id
                == Base.metadata.tables["chat_messages"].c.chat_session_id,
            )
            .where(Base.metadata.tables["chat_sessions"].c.organization_id == org)
        )
    ).scalar_one()
    role = uuid4()
    share = uuid4()
    await put(session, "org_sso_configs", organization_id=org, domain="a.example", enabled=True,
              sp_entity_id="sp", sp_acs_url="acs")  # fmt: skip
    await put(session, "org_scim_configs", organization_id=org, enabled=True,
              token_hash="SCIM-SECRET-HASH", token_hint="abcd")  # fmt: skip
    await put(session, "org_domain_verifications", organization_id=org, domain="a.example",
              status="verified", verification_token="DNS-TOKEN-A", verified_at=now)  # fmt: skip
    await put(session, "webhooks", organization_id=org, name="hook", url="https://x.example/h",
              secret_prefix="whsec_ab", secret_hash="WEBHOOK-SECRET-HASH", status="active")  # fmt: skip
    await put(session, "answer_shares", id=share, organization_id=org, chat_message_id=message,
              shared_by_user_id=world.user_shared, token="SHARE-TOKEN-A",
              allowed_user_ids=[str(world.user_a)])  # fmt: skip
    await put(session, "custom_roles", id=role, organization_id=org, name="auditor")
    for permission in (next(iter(PermissionType)).value, "bogus.permission"):
        await put(session, "custom_role_permissions", custom_role_id=role, permission=permission)
    for flag in (next(iter(_SETTINGS_ATTR)), "bogus_flag"):
        await put(session, "org_feature_flag_overrides", organization_id=org, flag_name=flag,
                  enabled=True)  # fmt: skip
    await put(session, "audit_logs", organization_id=org, user_id=world.user_a, action="doc.read",
              resource_type="document")  # fmt: skip
    await put(session, "usage_events", organization_id=org, user_id=world.user_a,
              event_type="chat.query")  # fmt: skip
    await put(session, "notifications", organization_id=org, user_id=world.user_a,
              event_type=next(iter(NotificationEventType)).value, title="t")  # fmt: skip
    chunk = await session.get(DocumentChunk, world.chunk_ids_a[1])
    assert chunk is not None
    chunk.parent_chunk_id = world.chunk_ids_a[0]
    duplicate = await session.get(Document, world.doc_a2)
    assert duplicate is not None
    duplicate.duplicate_of_document_id = world.doc_a1
    await session.commit()
    return {"share": share, "role": role, "message": message}
