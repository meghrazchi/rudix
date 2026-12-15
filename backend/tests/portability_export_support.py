"""Seed data and fakes for the export tests (R17-04, R17-05)."""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.base import Base
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.portability.services.export.runner import ExportDeps
from app.models.api_key import ApiKey
from app.models.chat import ChatMessage, ChatSession
from app.models.citation import Citation
from app.models.document import DocumentChunk
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User
from tests.portability_archive_support import fast_limits

SECRET_HASH = "SEEDED-PASSWORD-HASH-d41d8cd98f00b204"
SECRET_KEY_HASH = "SEEDED-API-KEY-HASH-9e107d9d372bb682"
CONTENT_A = b"alpha document bytes " * 50
CONTENT_B = b"beta document bytes " * 40


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FakeS3:
    """The few boto3 client calls the export uses, backed by a dict."""

    def __init__(self, objects: dict[str, bytes] | None = None) -> None:
        self.objects = dict(objects or {})
        self.uploads: dict[str, bytes] = {}
        self.deleted: list[str] = []
        self.fail_upload = False
        self.fail_keys: set[str] = set()

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if Key in self.fail_keys:
            raise ConnectionError("boom")
        if Key not in self.objects:
            error = Exception("missing")
            error.response = {"Error": {"Code": "NoSuchKey"}}  # type: ignore[attr-defined]
            raise error
        return {"Body": io.BytesIO(self.objects[Key])}

    def upload_file(self, path: str, bucket: str, key: str) -> None:
        if self.fail_upload:
            raise ConnectionError("upload failed")
        with open(path, "rb") as handle:
            self.uploads[key] = handle.read()

    def delete_object(self, *, Bucket: str, Key: str) -> None:
        self.deleted.append(Key)
        self.uploads.pop(Key, None)


class FakeQdrant:
    """``scroll`` over a fixed list of ``(id, vector, payload)`` in pages."""

    def __init__(
        self, points: list[tuple[Any, Any, dict[str, Any]]], *, fail: bool = False
    ) -> None:
        self.points = points
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    async def scroll(self, **kwargs: Any) -> tuple[list[Any], Any]:
        self.calls.append(kwargs)
        if self.fail:
            raise ConnectionError("qdrant down")
        start = int(kwargs["offset"] or 0)
        limit = int(kwargs["limit"])
        page = self.points[start : start + limit]
        records = [SimpleNamespace(id=i, vector=v, payload=p) for i, v, p in page]
        nxt = start + limit
        return records, (nxt if nxt < len(self.points) else None)


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def data(self) -> list[dict[str, Any]]:
        return self._rows


class _GraphSession:
    def __init__(self, driver: FakeNeo4j) -> None:
        self._driver = driver

    async def __aenter__(self) -> _GraphSession:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def run(self, query: str, params: dict[str, Any]) -> _Result:
        self._driver.queries.append((query, params))
        if self._driver.fail:
            raise ConnectionError("neo4j down")
        rows = self._driver.nodes if "labels(n)" in query else self._driver.edges
        after = [r for r in rows if r["id"] > params["last"]][: params["limit"]]
        return _Result(after)


class FakeNeo4j:
    def __init__(
        self, nodes: list[dict[str, Any]], edges: list[dict[str, Any]], *, fail: bool = False
    ) -> None:
        self.nodes, self.edges, self.fail = nodes, edges, fail
        self.queries: list[tuple[str, dict[str, Any]]] = []

    def session(self, **_: Any) -> _GraphSession:
        return _GraphSession(self)


@dataclass
class World:
    org_a: UUID
    org_b: UUID
    user_shared: UUID  # member of A and B
    user_a: UUID
    user_b: UUID
    doc_a1: UUID
    doc_a2: UUID
    doc_a_missing: UUID
    doc_b: UUID
    chunk_ids_a: list[UUID] = field(default_factory=list)
    storage: dict[str, bytes] = field(default_factory=dict)

    def key_a(self, name: str) -> str:
        return key_in(self.org_a, self.user_a, name)


def key_in(org: UUID, user: UUID, name: str) -> str:
    """An upload key in the layout the upload workflow really writes."""
    return f"uploads/{org}/{user}/{name}"


async def _document(
    session: AsyncSession, org: UUID, user: UUID, name: str, key: str, content: bytes | None
) -> UUID:
    document_id = uuid4()
    await DocumentRepository().create_document(
        session,
        document_id=document_id,
        organization_id=org,
        uploaded_by_user_id=user,
        filename=name,
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=key,
        checksum=sha(content) if content is not None else None,
        status="indexed",
    )
    return document_id


async def seed_world(session: AsyncSession) -> World:
    orgs = [Organization(name=n, slug=f"{n}-{uuid4().hex[:6]}") for n in ("A", "B")]
    session.add_all(orgs)
    await session.flush()
    org_a, org_b = orgs[0].id, orgs[1].id
    users = []
    for tag, home in (("shared", org_a), ("a", org_a), ("b", org_b)):
        users.append(
            User(
                organization_id=home,
                external_auth_id=f"ext-{tag}-{uuid4().hex[:6]}",
                email=f"{tag}-{uuid4().hex[:6]}@example.com",
                hashed_password=SECRET_HASH,
            )
        )
    session.add_all(users)
    await session.flush()
    users[0].avatar_url = f"avatars/{users[0].id}/face.png"
    shared, user_a, user_b = (u.id for u in users)
    for org, user in ((org_a, shared), (org_b, shared), (org_a, user_a), (org_b, user_b)):
        session.add(
            OrganizationMember(organization_id=org, user_id=user, role=OrganizationRole.owner.value)
        )
    await session.flush()
    key_a = lambda name: key_in(org_a, user_a, name)  # noqa: E731
    key_b = key_in(org_b, user_b, "other.pdf")
    storage = {
        key_a("one.pdf"): CONTENT_A,
        key_a("two.pdf"): CONTENT_A,  # same bytes as one.pdf: stored once
        key_b: CONTENT_B,
        users[0].avatar_url: b"\x89PNG-face",
    }
    doc_a1 = await _document(session, org_a, shared, "one.pdf", key_a("one.pdf"), CONTENT_A)
    doc_a2 = await _document(session, org_a, user_a, "two.pdf", key_a("two.pdf"), CONTENT_A)
    doc_missing = await _document(session, org_a, user_a, "gone.pdf", key_a("gone.pdf"), None)
    doc_b = await _document(session, org_b, user_b, "other.pdf", key_b, CONTENT_B)
    chunks = []
    for document_id, index in ((doc_a1, 0), (doc_a1, 1), (doc_b, 0)):
        chunks.append(
            DocumentChunk(
                id=uuid4(),
                document_id=document_id,
                page_number=1,
                chunk_index=index,
                text=f"chunk text {index}",
                token_count=3,
                embedding_model="test-model",
                index_version="v1",
                qdrant_point_id=f"{document_id}:v1:{index}",
            )
        )
    session.add_all(chunks)
    sessions = [
        ChatSession(organization_id=o, user_id=u, title="t")
        for o, u in ((org_a, shared), (org_b, user_b))
    ]
    session.add_all(sessions)
    await session.flush()
    messages = [
        ChatMessage(chat_session_id=s.id, role="user", content=f"question {i}")
        for i, s in enumerate(sessions)
    ]
    session.add_all(messages)
    await session.flush()
    session.add_all(
        [
            Citation(chat_message_id=m.id, document_id=d, chunk_id=c.id, text_snippet="snippet")
            for m, d, c in ((messages[0], doc_a1, chunks[0]), (messages[1], doc_b, chunks[2]))
        ]
    )
    session.add_all(
        [
            ApiKey(organization_id=o, name="k", key_prefix="rudix_ab", key_hash=h, scopes=[])
            for o, h in ((org_a, SECRET_KEY_HASH), (org_b, "other-org-hash-0001"))
        ]
    )
    await session.commit()
    return World(
        org_a, org_b, shared, user_a, user_b, doc_a1, doc_a2, doc_missing, doc_b,
        [chunks[0].id, chunks[1].id], storage,
    )  # fmt: skip


def make_deps(
    session: AsyncSession,
    storage: FakeS3 | None = None,
    qdrant: FakeQdrant | None = None,
    graph: FakeNeo4j | None = None,
    **overrides: Any,
) -> ExportDeps:
    factory = async_sessionmaker(bind=session.bind, class_=AsyncSession, expire_on_commit=False)
    values: dict[str, Any] = {
        "tables": Base.metadata.tables,
        "limits": fast_limits(),
        "session_factory": factory,
        "storage_client": storage,
        "qdrant_client": qdrant,
        "graph_driver": graph,
        "batch_size": 2,
    }
    values.update(overrides)
    return ExportDeps(**values)


class MemorySink:
    """In-memory ``ProgressSink`` that can request cancellation after N cancel checks."""

    def __init__(self, cancel_after: int | None = None) -> None:
        self.published: list[tuple[str, dict[str, Any]]] = []
        self.checks = 0
        self.cancel_after = cancel_after

    async def publish(self, stage: str, progress: dict[str, Any]) -> None:
        self.published.append((stage, progress))

    async def cancel_requested(self) -> bool:
        self.checks += 1
        return self.cancel_after is not None and self.checks > self.cancel_after


class StageCancelSink(MemorySink):
    """Requests cancellation on the second cancel check after entering ``stage``."""

    def __init__(self, stage: str) -> None:
        super().__init__()
        self.target = stage
        self.stage = ""
        self.count = 0

    async def publish(self, stage: str, progress: dict[str, Any]) -> None:
        await super().publish(stage, progress)
        if stage != self.stage:
            self.stage, self.count = stage, 0

    async def cancel_requested(self) -> bool:
        if self.stage != self.target:
            return False
        self.count += 1
        return self.count > 1
