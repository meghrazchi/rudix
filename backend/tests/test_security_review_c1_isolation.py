"""Document-level authorization on the agent, MCP, and graph paths (1.0.0, C1, R10-04).

Two fixed findings, each checked with an explicit resource deny on one document of the
caller's own organisation (organisation isolation was already enforced):

- the agent and MCP document tools ran only the organisation check, so a member reached a
  document the policy engine hides from the UI; they now run the same policy evaluation as
  the HTTP routes (list, view, cite);
- graph-expanded chunks joined the retrieval set after the citation filter; they now pass
  it too.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from types import TracebackType
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.auth.token_codec import create_app_access_token
from app.clients import qdrant_client as qdrant_module
from app.core.config import settings
from app.db.tenant_context import TenantIsolationError, tenant_scoped_session
from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.schemas import ToolCall
from app.domains.agents.services import (
    AgentToolExecutor,
    DocumentIntelligenceToolService,
    ToolRegistry,
    build_default_tool_specs,
    register_document_intelligence_handlers,
)
from app.domains.agents.services.document_access import filter_authorized_documents
from app.domains.documents.repositories.documents import DocumentRepository
from app.interfaces.http import chat as chat_api
from app.models import Organization, User
from app.models.authorization import ResourceAccessDeny
from app.models.document import Document
from app.models.enums import AgentRunStatus, DocumentStatus, OrganizationRole
from app.models.organization_member import OrganizationMember
from tests.test_chat_query_api import (
    FakeQdrantClient,
    FakeQdrantResult,
    _auth_headers,
    _inject_providers,
    _seed_document_with_chunk,
    _seed_principal,
    chat_query_client,  # noqa: F401 - fixture
)

pytestmark = pytest.mark.isolation


class _SessionScope(AbstractAsyncContextManager[AsyncSession]):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def __aenter__(self) -> AsyncSession:
        return self._session

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool:
        return False


def _factory(session: AsyncSession) -> Callable[[], _SessionScope]:
    return lambda: _SessionScope(session)


async def _seed(db_session: AsyncSession) -> dict[str, UUID]:
    org = Organization(name="C1 Org", slug=f"c1-org-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.flush()
    member = User(
        organization_id=org.id,
        external_auth_id=f"c1-member-{uuid4().hex[:8]}",
        email=f"c1-member-{uuid4().hex[:8]}@example.com",
    )
    db_session.add(member)
    await db_session.flush()
    db_session.add(
        OrganizationMember(
            organization_id=org.id, user_id=member.id, role=OrganizationRole.member.value
        )
    )
    repository = DocumentRepository()
    ids: dict[str, UUID] = {"org": org.id, "member": member.id}
    for key, name in (("open", "Open Policy.pdf"), ("denied", "Denied Policy.pdf")):
        document = await repository.create_document(
            db_session,
            organization_id=org.id,
            uploaded_by_user_id=member.id,
            filename=name,
            file_type="pdf",
            storage_bucket="documents",
            storage_object_key=f"c1/{uuid4()}.pdf",
            status=DocumentStatus.indexed.value,
        )
        await repository.create_document_chunk(
            db_session,
            document_id=document.id,
            chunk_index=0,
            page_number=1,
            text=f"{name} chunk text.",
            token_count=4,
            embedding_model="text-embedding-3-small",
            index_version=settings.document_index_version,
            qdrant_point_id=str(uuid4()),
        )
        ids[key] = document.id
    db_session.add(
        ResourceAccessDeny(
            organization_id=org.id,
            user_id=member.id,
            principal_type="user",
            principal_value=str(member.id),
            resource_type="document",
            resource_id=str(ids["denied"]),
            action="read_only",
            status="active",
        )
    )
    await db_session.commit()
    return ids


def _principal(ids: dict[str, UUID], role: str = "member") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(ids["member"]),
        organization_id=str(ids["org"]),
        email="c1@example.com",
        roles=[role],
        auth_provider="app",
    )


async def _run(
    db_session: AsyncSession,
    ids: dict[str, UUID],
    tool_name: str,
    arguments: dict[str, object],
    *,
    role: str = "member",
) -> object:
    service = DocumentIntelligenceToolService(session_factory=_factory(db_session))
    registry = ToolRegistry(specs=build_default_tool_specs())
    register_document_intelligence_handlers(registry=registry, service=service)
    executor = AgentToolExecutor(registry=registry, repository=AgentRunRepository())
    run = await AgentRunRepository().create_agent_run(
        db_session,
        organization_id=ids["org"],
        user_id=ids["member"],
        status=AgentRunStatus.running.value,
    )
    call = ToolCall(
        run_id=str(run.id),
        tool_name=tool_name,
        organization_id=str(ids["org"]),
        user_id=str(ids["member"]),
        arguments=arguments,
    )
    return await executor.execute(session=db_session, call=call, principal=_principal(ids, role))


async def test_search_documents_hides_a_denied_document(db_session: AsyncSession) -> None:
    ids = await _seed(db_session)
    result = await _run(db_session, ids, "search_documents", {"query": "Policy"})
    assert result.success is True  # type: ignore[attr-defined]
    output = result.output  # type: ignore[attr-defined]
    assert [item["document_id"] for item in output["items"]] == [str(ids["open"])]
    assert output["total"] == 1


async def test_search_documents_shows_everything_to_an_admin(db_session: AsyncSession) -> None:
    ids = await _seed(db_session)
    result = await _run(db_session, ids, "search_documents", {"query": "Policy"}, role="admin")
    output = result.output  # type: ignore[attr-defined]
    assert {item["document_id"] for item in output["items"]} == {
        str(ids["open"]),
        str(ids["denied"]),
    }
    assert output["total"] == 2


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("get_document_detail", {"document_id": "denied"}),
        ("list_document_chunks", {"document_id": "denied"}),
        ("summarize_document", {"document_id": "denied"}),
        ("answer_from_context", {"question": "What?", "document_ids": ["denied"]}),
        ("compare_documents", {"document_ids": ["open", "denied"]}),
    ],
)
async def test_document_tools_refuse_a_denied_document_like_a_missing_one(
    db_session: AsyncSession, tool_name: str, arguments: dict[str, object]
) -> None:
    ids = await _seed(db_session)

    def _resolve(value: object) -> object:
        if isinstance(value, list):
            return [str(ids[item]) for item in value]
        return str(ids[value]) if value in ids else value  # type: ignore[index]

    resolved = {
        key: (_resolve(value) if key.startswith("document") else value)
        for key, value in arguments.items()
    }
    result = await _run(db_session, ids, tool_name, resolved)
    assert result.success is False  # type: ignore[attr-defined]
    error = result.error  # type: ignore[attr-defined]
    assert error.code.value == "authorization_failed"
    assert "Denied Policy" not in error.safe_message


async def test_document_detail_of_an_allowed_document_still_works(
    db_session: AsyncSession,
) -> None:
    ids = await _seed(db_session)
    result = await _run(db_session, ids, "get_document_detail", {"document_id": str(ids["open"])})
    assert result.success is True  # type: ignore[attr-defined]


async def test_filter_without_a_user_uuid_still_applies_the_policy(
    db_session: AsyncSession,
) -> None:
    ids = await _seed(db_session)
    documents = [await db_session.get(Document, ids["open"])]
    principal = AuthenticatedPrincipal(
        user_id="svc_not-a-uuid",
        organization_id=str(ids["org"]),
        email=None,
        roles=["member"],
        auth_provider="app",
    )
    kept = await filter_authorized_documents(
        db_session,
        principal=principal,
        organization_id=ids["org"],
        documents=[doc for doc in documents if doc is not None],
        action=Action.view,
    )
    assert [doc.id for doc in kept] == [ids["open"]]
    assert (
        await filter_authorized_documents(
            db_session,
            principal=principal,
            organization_id=ids["org"],
            documents=[],
            action=Action.view,
        )
        == []
    )


async def test_graph_expanded_chunks_of_a_denied_document_never_reach_the_answer(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, organization, _ = await _seed_principal(db_session)
    allowed, allowed_chunk = await _seed_document_with_chunk(
        db_session,
        organization=organization,
        uploader=user,
        filename="allowed.pdf",
        text="Employees receive twenty days of annual leave.",
    )
    denied, denied_chunk = await _seed_document_with_chunk(
        db_session,
        organization=organization,
        uploader=user,
        filename="denied.pdf",
        text="Restricted board minutes about annual leave.",
    )
    db_session.add(
        ResourceAccessDeny(
            organization_id=organization.id,
            user_id=user.id,
            principal_type="user",
            principal_value=str(user.id),
            resource_type="document",
            resource_id=str(denied.id),  # type: ignore[attr-defined]
            action="cite",
            status="active",
        )
    )
    await db_session.commit()
    qdrant_module.qdrant_client = FakeQdrantClient(
        [
            FakeQdrantResult(
                score=0.92,
                payload={
                    "organization_id": str(organization.id),
                    "document_id": str(allowed.id),  # type: ignore[attr-defined]
                    "chunk_id": str(allowed_chunk.id),
                    "filename": "allowed.pdf",
                    "page_number": 1,
                    "text": "Employees receive twenty days of annual leave.",
                },
            )
        ]
    )
    chat_provider, _ = _inject_providers(
        monkeypatch,
        answer=(
            '{"answer":"Employees receive twenty days of annual leave.",'
            '"not_found":false,"citations":[]}'
        ),
    )
    monkeypatch.setattr(chat_api._feature_flag_service, "is_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(settings, "feature_enable_graph_rag", True)
    monkeypatch.setattr(
        chat_api._graph_retrieval_service,
        "expand",
        AsyncMock(
            return_value=chat_api.GraphRetrievalResult(
                chunks=[
                    chat_api.GraphRetrievedChunk(
                        document_id=denied.id,  # type: ignore[attr-defined]
                        chunk_id=denied_chunk.id,
                        filename="denied.pdf",
                        page_number=1,
                        text="Restricted board minutes about annual leave.",
                        similarity_score=0.95,
                        graph_score=0.95,
                        graph_hops=1,
                    )
                ],
                graph_context_enabled=True,
                graph_context_used=True,
                graph_chunk_count=1,
            )
        ),
    )
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(organization.id), expires_in_seconds=600
    )

    response = await chat_query_client.post(
        "/api/v1/chat",
        headers=_auth_headers(token=token, organization_id=str(organization.id)),
        json={"question": "How much annual leave?", "top_k": 3, "rerank": False},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["debug"]["retrieval_count"] == 1
    cited = {citation["document_id"] for citation in payload["citations"]}
    assert str(denied.id) not in cited  # type: ignore[attr-defined]
    prompts = " ".join(str(call) for call in chat_provider.calls)
    assert "Restricted board minutes" not in prompts


# --- ORM guard: deletes -----------------------------------------------------------------


async def _two_tenant_documents(db_session: AsyncSession) -> tuple[UUID, Document, Document]:
    org_a = Organization(name="Guard A", slug=f"guard-a-{uuid4().hex[:8]}")
    org_b = Organization(name="Guard B", slug=f"guard-b-{uuid4().hex[:8]}")
    db_session.add_all([org_a, org_b])
    await db_session.flush()
    user = User(
        organization_id=org_a.id,
        external_auth_id=f"guard-{uuid4().hex[:8]}",
        email=f"guard-{uuid4().hex[:8]}@example.com",
    )
    db_session.add(user)
    await db_session.flush()
    documents = []
    for org in (org_a, org_b):
        document = Document(
            organization_id=org.id,
            uploaded_by_user_id=user.id,
            filename="guard.pdf",
            file_type="pdf",
            storage_bucket="documents",
            storage_object_key=f"{org.id}/guard.pdf",
            status=DocumentStatus.indexed.value,
        )
        db_session.add(document)
        documents.append(document)
    await db_session.commit()
    return org_a.id, documents[0], documents[1]


async def test_tenant_guard_blocks_a_cross_tenant_delete(db_session: AsyncSession) -> None:
    org_a, _own, foreign = await _two_tenant_documents(db_session)
    foreign_id = foreign.id
    with tenant_scoped_session(db_session, org_a):
        await db_session.delete(foreign)
        with pytest.raises(TenantIsolationError, match="Cross-tenant delete blocked"):
            await db_session.flush()
    await db_session.rollback()
    assert await db_session.get(Document, foreign_id) is not None


async def test_tenant_guard_allows_a_delete_in_the_bound_tenant(db_session: AsyncSession) -> None:
    org_a, own, _foreign = await _two_tenant_documents(db_session)
    own_id = own.id
    with tenant_scoped_session(db_session, org_a):
        await db_session.delete(own)
        await db_session.flush()
    await db_session.commit()
    assert await db_session.get(Document, own_id) is None
