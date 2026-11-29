# ruff: noqa: I001
from tests.cov_http3_support import seed_org, seed_user

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.reports.services.answer_quality_service import AnswerQualityService
from app.models.chat import ChatMessage, ChatSession
from app.models.citation import Citation
from app.models.collection import Collection, CollectionDocument
from app.models.document import Document
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.usage import UsageEvent
from app.models.user import User

pytest_plugins = ["tests.cov_http3_support"]


@dataclass
class World:
    org: Organization
    user: User
    open_collection: Collection
    admin_collection: Collection
    open_doc: Document
    shared_doc: Document
    secret_doc: Document
    open_msg: ChatMessage
    shared_msg: ChatMessage
    secret_msg: ChatMessage
    bare_msg: ChatMessage


async def _doc(db: AsyncSession, org_id: UUID, name: str) -> Document:
    doc = Document(
        id=uuid4(),
        organization_id=org_id,
        filename=name,
        original_filename=name,
        file_size=10,
        mime_type="application/pdf",
        status="indexed",
        storage_path=f"p/{name}",
    )
    db.add(doc)
    await db.flush()
    return doc


def _event(org_id: UUID, user_id: UUID | None, msg: ChatMessage, **meta: object) -> UsageEvent:
    return UsageEvent(
        organization_id=org_id,
        user_id=user_id,
        event_type="trust.answer_metrics",
        created_at=datetime.now(tz=UTC),
        metadata_json={"message_id": str(msg.id), **meta},
    )


async def _world(db: AsyncSession) -> World:
    org = await seed_org(db)
    user, _ = await seed_user(db, org, OrganizationRole.admin)
    open_c = Collection(organization_id=org.id, name="Open", access_policy="org_wide")
    admin_c = Collection(organization_id=org.id, name="Secret", access_policy="admin_only")
    db.add_all([open_c, admin_c])
    chat = ChatSession(organization_id=org.id, user_id=user.id, title="q")
    db.add(chat)
    await db.flush()
    open_doc = await _doc(db, org.id, "open.pdf")
    shared_doc = await _doc(db, org.id, "shared.pdf")
    secret_doc = await _doc(db, org.id, "secret.pdf")
    db.add_all(
        [
            CollectionDocument(collection_id=open_c.id, document_id=open_doc.id),
            CollectionDocument(collection_id=open_c.id, document_id=shared_doc.id),
            CollectionDocument(collection_id=admin_c.id, document_id=shared_doc.id),
            CollectionDocument(collection_id=admin_c.id, document_id=secret_doc.id),
        ]
    )
    msgs = [
        ChatMessage(chat_session_id=chat.id, role="assistant", content=text)
        for text in ("open", "shared", "secret", "bare")
    ]
    db.add_all(msgs)
    await db.flush()
    open_msg, shared_msg, secret_msg, bare_msg = msgs
    for msg, doc in ((open_msg, open_doc), (shared_msg, shared_doc), (secret_msg, secret_doc)):
        db.add(
            Citation(chat_message_id=msg.id, document_id=doc.id, chunk_id=uuid4(), text_snippet="s")
        )
    # a repeated citation of the same page must not duplicate the source
    db.add(
        Citation(
            chat_message_id=open_msg.id,
            document_id=open_doc.id,
            chunk_id=uuid4(),
            text_snippet="again",
        )
    )
    db.add_all(
        [
            _event(org.id, user.id, open_msg, trust_level="high", confidence_score=0.9),
            _event(
                org.id,
                user.id,
                shared_msg,
                trust_level="low",
                confidence_score=0.2,
                stale_source_warning=True,
            ),
            _event(org.id, user.id, secret_msg, trust_level="low", confidence_score=0.1),
            _event(org.id, None, bare_msg, trust_level="medium", confidence_score=0.5),
            UsageEvent(
                organization_id=org.id,
                user_id=user.id,
                event_type="trust.answer_metrics",
                created_at=datetime.now(tz=UTC),
                metadata_json={"message_id": "not-a-uuid"},
            ),
        ]
    )
    await db.flush()
    return World(
        org, user, open_c, admin_c, open_doc, shared_doc, secret_doc, open_msg, shared_msg,
        secret_msg, bare_msg,
    )  # fmt: skip


async def _report(db: AsyncSession, w: World, roles: list[str], **overrides: object):
    args: dict[str, object] = {
        "organization_id": w.org.id,
        "viewer_user_id": w.user.id,
        "viewer_roles": roles,
        "from_at": datetime.now(tz=UTC) - timedelta(hours=1),
        "to_at": datetime.now(tz=UTC) + timedelta(hours=1),
        "collection_id": None,
        "source_id": None,
        "user_id": None,
        "warning": None,
        "confidence_level": None,
        "page": 1,
        "page_size": 50,
        "sort": "confidence",
        "direction": "desc",
    }
    args.update(overrides)
    return await AnswerQualityService().build_report(db, **args)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_member_viewer_never_sees_answers_citing_restricted_collections(
    db_session: AsyncSession,
) -> None:
    w = await _world(db_session)
    member_view = await _report(db_session, w, ["member"], viewer_user_id=uuid4())
    ids = {row.message_id for row in member_view.items}
    # the secret document lives only in an admin-only collection, so its answer is hidden
    assert w.secret_msg.id not in ids
    assert w.shared_msg.id in ids  # also in an org-wide collection, which the viewer can open
    assert ids == {w.open_msg.id, w.shared_msg.id, w.bare_msg.id}

    admin_view = await _report(db_session, w, ["admin"])
    assert w.secret_msg.id in {row.message_id for row in admin_view.items}


@pytest.mark.asyncio
async def test_report_filters_by_collection_source_user_warning_and_level(
    db_session: AsyncSession,
) -> None:
    w = await _world(db_session)

    by_collection = await _report(db_session, w, ["admin"], collection_id=w.open_collection.id)
    assert {r.message_id for r in by_collection.items} == {w.open_msg.id, w.shared_msg.id}

    by_source = await _report(db_session, w, ["admin"], source_id=w.secret_doc.id)
    assert [r.message_id for r in by_source.items] == [w.secret_msg.id]
    assert by_source.items[0].source_name == "secret.pdf"

    by_user = await _report(db_session, w, ["admin"], user_id=w.user.id)
    assert w.bare_msg.id not in {r.message_id for r in by_user.items}
    assert {r.message_id for r in by_user.items} == {
        w.open_msg.id,
        w.shared_msg.id,
        w.secret_msg.id,
    }

    by_warning = await _report(db_session, w, ["admin"], warning="stale_source")
    assert [r.message_id for r in by_warning.items] == [w.shared_msg.id]
    assert (await _report(db_session, w, ["admin"], warning="all")).pagination.total == 4

    by_level = await _report(db_session, w, ["admin"], confidence_level="low")
    assert {r.message_id for r in by_level.items} == {w.shared_msg.id, w.secret_msg.id}
    assert (await _report(db_session, w, ["admin"], confidence_level="all")).pagination.total == 4


@pytest.mark.asyncio
async def test_report_collapses_duplicate_sources_per_message(db_session: AsyncSession) -> None:
    w = await _world(db_session)
    service = AnswerQualityService()
    accessible = {w.open_collection.id}
    sources, restricted = await service._source_map(
        db_session,
        organization_id=w.org.id,
        message_ids=[w.open_msg.id, w.secret_msg.id],
        accessible_collection_ids=accessible,
    )
    assert [s.document_name for s in sources[w.open_msg.id]] == ["open.pdf"]
    assert restricted == {w.secret_msg.id}
    assert await service._source_map(
        db_session, organization_id=w.org.id, message_ids=[], accessible_collection_ids=accessible
    ) == ({}, set())


@pytest.mark.asyncio
async def test_detail_hides_restricted_and_missing_messages(db_session: AsyncSession) -> None:
    w = await _world(db_session)
    service = AnswerQualityService()
    common = {"organization_id": w.org.id, "viewer_user_id": uuid4()}

    visible = await service.get_detail(
        db_session, viewer_roles=["member"], message_id=w.open_msg.id, **common
    )
    assert visible is not None
    assert visible.final_answer == "open"

    # unknown message id -> no trust event
    assert (
        await service.get_detail(db_session, viewer_roles=["admin"], message_id=uuid4(), **common)
        is None
    )
    # restricted for members: the row is filtered out of the report so there is no detail
    assert (
        await service.get_detail(
            db_session, viewer_roles=["member"], message_id=w.secret_msg.id, **common
        )
        is None
    )
    # message row removed after the event was recorded
    await db_session.delete(w.bare_msg)
    await db_session.flush()
    assert (
        await service.get_detail(
            db_session, viewer_roles=["admin"], message_id=w.bare_msg.id, **common
        )
        is None
    )
