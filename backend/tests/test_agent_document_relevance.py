"""Plan runs without chosen documents find documents by content, within the caller's access."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.schemas import AgentRuntimeMode, AgentRuntimeRequest, ToolCall
from app.domains.agents.services import DocumentIntelligenceToolService, document_intelligence_tools
from app.domains.agents.services.runtime_plan import MAX_SELECTED_DOCUMENTS, build_plan
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.documents.services.ai_restriction import search_exclusions
from app.models.authorization import ResourceAccessDeny
from app.models.document import Document
from app.models.enums import DocumentStatus, OrganizationRole
from tests import test_agent_runs_api as base
from tests.test_security_review_c1_isolation import _factory


class FakeRetrieval:
    """A vector index: ``hits`` are document ids, one per passage, the best match first."""

    embedding_model = "text-embedding-3-small"

    def __init__(self, hits: list[UUID]) -> None:
        self.hits = hits
        self.scopes: list[list[UUID] | None] = []
        self.embedded: list[str] = []

    def _search(self, scope: list[UUID] | None, top_k: int) -> list[Any]:
        self.scopes.append(scope)
        hidden = set(search_exclusions())
        return [
            SimpleNamespace(document_id=hit, similarity_score=0.5)
            for hit in self.hits
            if str(hit) not in hidden and (scope is None or hit in scope)
        ][:top_k]

    async def embed_and_retrieve(self, **kwargs: Any) -> Any:
        self.embedded.append(kwargs["question"])
        return SimpleNamespace(
            query_vector=[0.1],
            embedding_prompt_tokens=7,
            candidates=self._search(kwargs["document_ids"], kwargs["initial_top_k"]),
        )

    async def aretrieve_candidates(self, **kwargs: Any) -> Any:
        assert kwargs["query_vector"] == [0.1]
        return self._search(kwargs["document_ids"], kwargs["initial_top_k"])


class World:
    def __init__(self, db: AsyncSession, user: Any, org: Any) -> None:
        self.db, self.user, self.org = db, user, org

    async def add(
        self, name: str, *, days_old: int = 0, status: str = DocumentStatus.indexed.value
    ) -> UUID:
        document: Document = await DocumentRepository().create_document(
            self.db,
            organization_id=self.org.id,
            uploaded_by_user_id=self.user.id,
            filename=name,
            file_type="pdf",
            storage_bucket="documents",
            storage_object_key=f"rel/{uuid4()}.pdf",
            status=status,
        )
        document.updated_at = datetime.now(UTC) - timedelta(days=days_old)
        await self.db.commit()
        return document.id

    async def deny(self, document_id: UUID) -> None:
        self.db.add(
            ResourceAccessDeny(
                organization_id=self.org.id,
                user_id=self.user.id,
                principal_type="user",
                principal_value=str(self.user.id),
                resource_type="document",
                resource_id=str(document_id),
                action="read_only",
                status="active",
            )
        )
        await self.db.commit()

    async def discover(
        self, retrieval: FakeRetrieval, *, role: str = "member", **arguments: Any
    ) -> dict[str, Any]:
        service = DocumentIntelligenceToolService(
            session_factory=_factory(self.db),  # type: ignore[arg-type]
            query_retrieval_service=retrieval,  # type: ignore[arg-type]
        )
        principal = AuthenticatedPrincipal(
            user_id=str(self.user.id),
            organization_id=str(self.org.id),
            roles=[role],
            auth_provider="app",
        )
        call = ToolCall(
            run_id=str(uuid4()),
            tool_name="search_documents",
            organization_id=str(self.org.id),
            user_id=str(self.user.id),
            arguments={"question": "travel rules", "status": "indexed", "limit": 10, **arguments},
        )
        return await service.search_documents(call, principal)


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    user, org, _ = await base._seed_principal(db_session, role=OrganizationRole.member)
    return World(db_session, user, org)


def _ids(output: dict[str, Any]) -> list[str]:
    return [item["document_id"] for item in output["items"]]


@pytest.mark.parametrize("mode", list(AgentRuntimeMode))
def test_the_plan_searches_for_the_task(mode: AgentRuntimeMode) -> None:
    plan = build_plan(request=AgentRuntimeRequest(objective="Explain travel rules", mode=mode))
    assert plan[0].tool_name == "search_documents"
    assert plan[0].arguments["question"] == "Explain travel rules"
    assert plan[0].arguments["limit"] == MAX_SELECTED_DOCUMENTS
    asked = build_plan(
        request=AgentRuntimeRequest(
            objective="Help me", question="What may I spend?", document_query="travel", mode=mode
        )
    )
    assert asked[0].arguments["question"] == "What may I spend?"
    assert asked[0].arguments["query"] == "travel"


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["member", "admin"])
async def test_an_old_relevant_document_is_found_before_recent_ones(
    world: World, role: str
) -> None:
    old = await world.add("Travel.pdf", days_old=900)
    recent = [await world.add(f"Note {index}.pdf") for index in range(12)]
    retrieval = FakeRetrieval([old, old, recent[3]])
    output = await world.discover(retrieval, role=role)
    assert _ids(output) == [str(old), str(recent[3])]
    assert output["sort_by"] == "relevance"
    assert output["debug"]["usage"]["total_tokens"] == 7
    assert retrieval.embedded == ["travel rules"]
    assert (retrieval.scopes[0] is None) is (role == "admin")


@pytest.mark.asyncio
async def test_only_readable_indexed_documents_take_places(world: World) -> None:
    hidden = await world.add("Hidden.pdf")
    failed = await world.add("Failed.pdf", status=DocumentStatus.failed.value)
    restricted = await world.add("Restricted.pdf")
    (await world.db.get(Document, restricted)).restricted_from_ai = True  # type: ignore[union-attr]
    readable = await world.add("Readable.pdf")
    await world.deny(hidden)
    # Passages of the hidden document would fill the whole result.
    retrieval = FakeRetrieval([*[hidden] * 60, failed, restricted, readable])
    assert _ids(await world.discover(retrieval)) == [str(readable)]
    assert hidden not in (retrieval.scopes[0] or [])
    # Admins search everything; the restriction and the status still hold.
    assert _ids(await world.discover(retrieval, role="admin")) == [str(hidden), str(readable)]


@pytest.mark.asyncio
async def test_a_large_organization_is_searched_as_a_whole_and_checked_after(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    hidden = await world.add("Hidden.pdf")
    readable = await world.add("Readable.pdf")
    await world.deny(hidden)
    monkeypatch.setattr(settings, "graph_relation_readable_max_documents", 1)
    retrieval = FakeRetrieval([*[hidden] * 60, readable])
    assert _ids(await world.discover(retrieval)) == [str(readable)]
    assert retrieval.scopes == [None, None]
    assert len(retrieval.embedded) == 1


@pytest.mark.asyncio
async def test_the_search_stops_at_the_limit_and_after_three_rounds(world: World) -> None:
    documents = [await world.add(f"Doc {index}.pdf") for index in range(5)]
    retrieval = FakeRetrieval([hit for document in documents for hit in [document] * 60])
    assert _ids(await world.discover(retrieval, limit=2)) == [str(d) for d in documents[:2]]
    assert len(retrieval.scopes) == 2
    assert _ids(await world.discover(retrieval)) == [str(d) for d in documents[:3]]


@pytest.mark.asyncio
async def test_a_file_name_query_narrows_the_search_when_it_matches(world: World) -> None:
    other = await world.add("Other.pdf")
    invoice = await world.add("Invoice.pdf")
    retrieval = FakeRetrieval([other, invoice])
    for role in ("member", "admin"):
        assert _ids(await world.discover(retrieval, role=role, query="invoice")) == [str(invoice)]
    # A task description that is no file name searches everything.
    output = await world.discover(retrieval, query="Compare our invoices with the policy")
    assert _ids(output) == [str(other), str(invoice)]


@pytest.mark.asyncio
async def test_without_a_match_the_recent_documents_follow(world: World) -> None:
    empty = await world.discover(FakeRetrieval([]), role="admin")
    assert empty["items"] == []
    document = await world.add("Only.pdf")
    output = await world.discover(FakeRetrieval([]), query="no such file")
    assert _ids(output) == [str(document)]
    assert output["sort_by"] == "updated_at"


def test_an_open_vector_client_is_used_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    client = object()
    monkeypatch.setattr(document_intelligence_tools.qdrant_module, "qdrant_client", client)
    service = DocumentIntelligenceToolService()
    assert service._resolve_qdrant_client() is client
