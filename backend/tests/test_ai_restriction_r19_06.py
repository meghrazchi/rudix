"""``restrict_from_ai`` on every assistant and agent path (1.9.0, R19-06)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from chat_b2_support import install_fake_redis, make_world, run_pipeline
from chat_golden_support import SeedDoc
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.permission_fingerprint import (
    compute_permission_fingerprint,
    readable_document_ids,
)
from app.application.chat.pipeline.stages.shortcut import _chunks_exist
from app.application.chat.scope_inventory import _build_scope_inventory_result
from app.application.graph import document_relation_api
from app.auth.policy_engine import Action
from app.core.config import settings
from app.domains.agents.services import document_access
from app.domains.chat.services.graph_retrieval_service import GraphRetrievalService
from app.domains.chat.services.keyword_search_query import (
    KeywordSearchPlan,
    build_keyword_search_statement,
)
from app.domains.chat.services.query_retrieval_service import QueryRetrievalService
from app.domains.connectors.services.source_provenance import SourceProvenanceService
from app.domains.documents.services import ai_restriction
from app.models.document import Document
from app.models.enums import OrganizationRole

pytestmark = pytest.mark.isolation

SECRET = "Annual leave of the works council is thirty days."
OPEN = "Employees receive twenty days of annual leave each calendar year."


async def _restrict(session: AsyncSession, document_id: UUID, value: bool = True) -> None:
    # As the scan does it: no ORM event, no reindex, nothing in Qdrant.
    await session.execute(
        update(Document).where(Document.id == document_id).values(restricted_from_ai=value)
    )
    await session.commit()
    for item in list(session.identity_map.values()):
        if isinstance(item, Document):
            await session.refresh(item)


async def _world(session: AsyncSession, monkeypatch: pytest.MonkeyPatch, role: Any) -> Any:
    docs = [SeedDoc("secret", SECRET, 0.95), SeedDoc("open", OPEN, 0.9)]
    return await make_world(session, monkeypatch, docs=docs, role=role)


def _prompts(world: Any) -> str:
    return " ".join(str(request) for _, request in world.provider.calls)


@pytest.mark.parametrize("role", [OrganizationRole.owner, OrganizationRole.member])
@pytest.mark.parametrize("cached", [False, True])
async def test_chat_never_sees_a_restricted_document(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, role: Any, cached: bool
) -> None:
    if cached:
        install_fake_redis(monkeypatch)
        monkeypatch.setattr(settings, "chat_answer_cache_enabled", True, raising=False)
        monkeypatch.setattr(settings, "chat_retrieval_cache_enabled", True, raising=False)
    world = await _world(db_session, monkeypatch, role)
    secret_id, _ = world.seeded["secret"]
    before = await run_pipeline(db_session, world.principal)
    assert secret_id in {chunk.document_id for chunk in before.retrieval.retrieved_chunks}

    await _restrict(db_session, secret_id)
    world.provider.calls.clear()
    after = await run_pipeline(db_session, world.principal)
    seen = {chunk.document_id for chunk in after.retrieval.retrieved_chunks}
    was = {chunk.document_id for chunk in before.retrieval.retrieved_chunks}
    # Fewer documents, never others.
    assert seen == was - {secret_id} and seen
    assert after.cache.answer_hit is None and not after.cache.retrieval_hit
    assert str(secret_id) not in {str(item.document_id) for item in after.generation.citations}
    assert "works council" not in _prompts(world)


async def test_a_scope_of_restricted_documents_only_finds_nothing(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch, OrganizationRole.owner)
    secret_id = world.seeded["secret"][0]
    await _restrict(db_session, secret_id)
    ctx = await run_pipeline(db_session, world.principal, document_ids=[str(secret_id)])
    assert ctx.generation.not_found and ctx.retrieval.retrieved_chunks == []


async def test_vector_search_leaves_restricted_documents_out_with_the_flag(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch, OrganizationRole.owner)
    secret_id = world.seeded["secret"][0]
    await _restrict(db_session, secret_id)
    seen: list[tuple[str, ...]] = []
    original = ai_restriction.excluded_from_search

    def record(document_ids: tuple[str, ...]) -> Any:
        seen.append(document_ids)
        return original(document_ids)

    from app.application.chat.pipeline.stages import retrieve

    monkeypatch.setattr(retrieve, "excluded_from_search", record)
    await run_pipeline(db_session, world.principal)
    monkeypatch.setattr(settings, "feature_enable_data_scan_policies_v2", True)
    await run_pipeline(db_session, world.principal)
    assert seen == [(), (str(secret_id),)]


def test_the_search_filter_only_removes() -> None:
    organization_id, excluded = uuid4(), str(uuid4())
    build = QueryRetrievalService()._query_filter
    arguments: dict[str, Any] = {
        "organization_id": organization_id,
        "document_ids": None,
        "index_version": None,
        "index_versions": None,
    }
    plain: Any = build(**arguments)
    assert plain.must_not is None
    with ai_restriction.excluded_from_search((excluded,)):
        cut: Any = build(**arguments)
    assert cut.must == plain.must
    [condition] = cut.must_not
    assert (condition.key, condition.match.any) == ("document_id", [excluded])
    assert ai_restriction.search_exclusions() == ()


async def test_scope_inventory_and_fingerprint(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch, OrganizationRole.member)
    secret_id, open_id = (world.seeded[key][0] for key in ("secret", "open"))
    access: dict[str, Any] = {
        "principal": world.principal,
        "organization_id": world.organization.id,
        "user_id": world.user.id,
        "user_roles": ["member"],
    }

    async def fingerprint() -> str | None:
        return await compute_permission_fingerprint(
            db_session, **access, document_ids=None, max_documents=100
        )

    before = await fingerprint()
    await _restrict(db_session, secret_id)
    assert await fingerprint() != before
    inventory = await _build_scope_inventory_result(db_session, **access, document_ids=None)
    assert [item.document_id for item in inventory.listed_documents] == [open_id]
    # People keep seeing the document in the graph view; the assistant's expansion does not.
    people = await readable_document_ids(db_session, **access, max_documents=100)
    assistant = await readable_document_ids(db_session, **access, max_documents=100, for_ai=True)
    assert people is not None and assistant is not None
    assert set(people) - set(assistant) == {str(secret_id)}
    await _restrict(db_session, secret_id, False)
    assert await fingerprint() is not None


async def test_verified_answer_graph_and_provenance_checks(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch, OrganizationRole.owner)
    org_id, ids = world.organization.id, world.seeded["secret"]
    citation: Any = SimpleNamespace(document_id=ids[0], chunk_id=ids[1])
    graph, provenance = GraphRetrievalService(), SourceProvenanceService()

    async def reads() -> tuple[bool, int, int]:
        return (
            await _chunks_exist(db_session, org_id, [citation]),
            len(
                await graph._load_chunk_rows(
                    db_session,
                    organization_id=org_id,
                    chunk_ids=[ids[1]],
                    allowed_document_ids=None,
                )
            ),
            len(
                await provenance.filter_active_chunks(
                    db_session,
                    organization_id=org_id,
                    chunks=[SimpleNamespace(document_id=ids[0])],
                )
            ),
        )

    assert await reads() == (True, 1, 1)
    await _restrict(db_session, ids[0])
    assert await reads() == (False, 0, 0)
    # A chunk without a usable document id is dropped, never passed on.
    broken = [SimpleNamespace(document_id="not-an-id")]
    assert (
        await provenance.filter_active_chunks(db_session, organization_id=org_id, chunks=broken)
        == []
    )


def test_keyword_search_filters_in_sql() -> None:
    statement = build_keyword_search_statement(
        plan=KeywordSearchPlan(
            multilingual=False, tenant_column=True, candidate_limit=10, question_config="english"
        ),
        query="leave",
        organization_id=uuid4(),
        document_ids=None,
        top_k=3,
        index_version=None,
        index_versions=None,
    )
    assert "documents.restricted_from_ai IS false" in str(statement)


@pytest.mark.parametrize("role", [OrganizationRole.owner, OrganizationRole.member])
async def test_agent_document_access(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, role: Any
) -> None:
    world = await _world(db_session, monkeypatch, role)
    secret_id, open_id = (world.seeded[key][0] for key in ("secret", "open"))
    await _restrict(db_session, secret_id)
    documents = [await db_session.get(Document, item) for item in (secret_id, open_id)]
    access: dict[str, Any] = {
        "principal": world.principal,
        "organization_id": world.organization.id,
    }
    allowed = await document_access.filter_authorized_documents(
        db_session,
        **access,
        documents=documents,  # type: ignore[arg-type]
        action=Action.view,
    )
    assert [item.id for item in allowed] == [open_id]
    people = await document_access.filter_authorized_documents(
        db_session,
        **access,
        documents=documents,  # type: ignore[arg-type]
        action=Action.view,
        for_people=True,
    )
    assert [item.id for item in people] == [secret_id, open_id]
    chunks = [
        SimpleNamespace(document_id=item) for item in (secret_id, str(open_id), "bad", uuid4())
    ]
    kept = await document_access.filter_chunks_by_document_access(
        db_session, **access, chunks=chunks
    )
    assert [str(item.document_id) for item in kept] == [str(open_id)]
    none: list[Any] = []
    assert (
        await document_access.filter_chunks_by_document_access(db_session, **access, chunks=none)
        == []
    )


async def test_the_relation_tools_do_not_name_restricted_documents(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch, OrganizationRole.owner)
    ids = [world.seeded[key][0] for key in ("secret", "open")]
    await _restrict(db_session, ids[0])
    wanted = [str(item) for item in ids]
    for for_ai, count in ((True, 1), (False, 2)):
        api = document_relation_api.DocumentRelationApiService(for_ai=for_ai)
        assert len(await api._refs(db_session, world.organization.id, wanted)) == count


async def test_other_organizations_documents_are_never_visible(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch, OrganizationRole.owner)
    document_id = world.seeded["open"][0]
    visible = await ai_restriction.visible_document_ids(
        db_session, organization_id=uuid4(), document_ids=[document_id]
    )
    assert visible == set()
    assert await ai_restriction.load_search_exclusions(db_session, organization_id=uuid4()) == ()
