"""Shared fakes for the ``tool_loop`` engine tests (R13-01): a scripted provider, tool
handlers, runtime and request builders, and the fixtures that switch the engine on."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.schemas import (
    AgentRuntimeMode,
    AgentRuntimeRequest,
    ToolCall,
    ToolEffectPolicy,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.services import AgentRuntime, ToolRegistry
from app.domains.agents.services import tool_loop as tool_loop_module
from app.domains.agents.services import tool_loop_budget as tool_loop_budget_module
from app.domains.ai.providers.context import ProviderContext
from app.domains.ai.providers.protocols import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    ProviderToolCall,
)
from app.domains.documents.repositories.documents import DocumentRepository
from app.models import Organization, User
from app.models.document import DocumentChunk
from app.models.enums import DocumentStatus

DOC_A = "11111111-1111-1111-1111-111111111111"
DOC_B = "33333333-3333-3333-3333-333333333333"
CHUNK = "22222222-2222-2222-2222-222222222222"
CHUNK_TEXT = "Grounded answer: remote work is allowed two days a week."


class ScriptedProvider:
    """Answers each model call with the next scripted response and keeps the requests."""

    def __init__(self, responses: list[ChatCompletionResponse | Exception]) -> None:
        self.responses = list(responses)
        self.requests: list[ChatCompletionRequest] = []
        self.contexts: list[tuple[ProviderContext, str | None]] = []

    def factory(self, ctx: ProviderContext, provider_key: str | None) -> ScriptedProvider:
        self.contexts.append((ctx, provider_key))
        return self

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def tool_payload(message: Any) -> Any:
    """The JSON a ``tool`` message carries, without the untrusted boundary lines (R13-05)."""
    lines = message.text.split("\n")
    assert lines[0].startswith("<<<CONTEXT ") and lines[-1].startswith("<<<END CONTEXT ")
    return json.loads("\n".join(lines[1:-1]))


def tool_calls(*calls: tuple[str, dict[str, Any] | str]) -> ChatCompletionResponse:
    return ChatCompletionResponse(
        content="",
        model="gpt-test",
        prompt_tokens=100,
        completion_tokens=10,
        total_tokens=110,
        latency_ms=5,
        tool_calls=tuple(
            ProviderToolCall(
                id=f"call-{index}-{name}",
                name=name,
                arguments=arguments if isinstance(arguments, str) else json.dumps(arguments),
            )
            for index, (name, arguments) in enumerate(calls)
        ),
        stop_reason="tool_use",
    )


def final(text: str = "Done.") -> ChatCompletionResponse:
    return ChatCompletionResponse(
        content=text,
        model="gpt-test",
        prompt_tokens=50,
        completion_tokens=5,
        total_tokens=55,
        latency_ms=5,
        stop_reason="end_turn",
    )


def principal(user_id: UUID, organization_id: UUID, role: str = "viewer") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(user_id),
        organization_id=str(organization_id),
        email="loop-user@example.com",
        roles=[role],
        auth_provider="app",
    )


@pytest_asyncio.fixture(name="subjects")
async def loop_subjects(db_session: AsyncSession) -> tuple[UUID, UUID, UUID]:
    org_a = Organization(name="Loop Org A", slug="loop-org-a")
    org_b = Organization(name="Loop Org B", slug="loop-org-b")
    db_session.add_all([org_a, org_b])
    await db_session.flush()
    user = User(organization_id=org_a.id, external_auth_id="loop-user", email="loop@example.com")
    db_session.add(user)
    await db_session.flush()
    await seed_cited_chunk(db_session, organization_id=org_a.id, user_id=user.id)
    return org_a.id, user.id, org_b.id


async def seed_cited_chunk(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    document_id: str = DOC_A,
    chunk_id: str = CHUNK,
    text: str = CHUNK_TEXT,
) -> None:
    """The indexed document and chunk the fake grounded tools cite (R13-04: the final
    answer reloads cited chunks by ID)."""
    await DocumentRepository().create_document(
        db_session,
        document_id=UUID(document_id),
        organization_id=organization_id,
        uploaded_by_user_id=user_id,
        filename="Policy.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"{organization_id}/{document_id}.pdf",
        status=DocumentStatus.indexed.value,
    )
    db_session.add(
        DocumentChunk(
            id=UUID(chunk_id),
            document_id=UUID(document_id),
            chunk_index=0,
            text=text,
            token_count=12,
            embedding_model="text-embedding-3-small",
            index_version=settings.document_index_version,
            page_number=1,
        )
    )
    await db_session.flush()


@pytest.fixture
def tool_loop_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "agent_runtime_mode", "tool_loop")
    monkeypatch.setattr(settings, "llm_default_provider", "openai")
    # A fixed price per model call, independent of the price catalogue.
    for module in (tool_loop_module, tool_loop_budget_module):
        monkeypatch.setattr(module, "estimate_llm_cost", lambda *_a, **_k: Decimal("0.01"))


def grounded(answer_key: str = "response") -> dict[str, Any]:
    return {
        answer_key: "Grounded answer",
        "not_found": False,
        "citations": [{"document_id": DOC_A, "chunk_id": CHUNK, "filename": "Policy.pdf"}],
        "confidence": {"score": 0.8, "category": "high"},
        "debug": {"usage": {"total_tokens": 40, "total_cost_usd": "0.001"}},
    }


def loop_registry(
    *,
    answer_error: Exception | None = None,
    answer_approval: bool = False,
    seen: list[ToolCall] | None = None,
) -> ToolRegistry:
    async def search(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del principal
        if seen is not None:
            seen.append(call)
        return {"total": 1, "items": [{"document_id": DOC_A, "status": "indexed"}]}

    async def answer(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del principal
        if seen is not None:
            seen.append(call)
        if answer_error is not None:
            raise answer_error
        return grounded()

    async def compare(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del call, principal
        return grounded("comparison")

    registry = ToolRegistry()
    for name, handler, approval in (
        ("search_documents", search, False),
        ("answer_from_context", answer, answer_approval),
        ("compare_documents", compare, False),
    ):
        registry.register_tool(
            spec=ToolSpec(
                name=name,
                description=f"Test tool {name} for the tool loop.",
                capability="documents.read",
                effect_policy=ToolEffectPolicy.read_only,
                required_roles=["viewer"],
                approval_required=approval,
                surfaces=[ToolSurface.api, ToolSurface.mcp],
            ),
            handler=handler,
        )
    return registry


def loop_runtime(provider: ScriptedProvider, registry: ToolRegistry | None = None) -> AgentRuntime:
    return AgentRuntime(
        registry=registry or loop_registry(), tool_loop_provider_factory=provider.factory
    )


def loop_request(**kwargs: Any) -> AgentRuntimeRequest:
    return AgentRuntimeRequest(
        objective="Answer the policy question",
        question="What does the policy say?",
        mode=AgentRuntimeMode.answer,
        **kwargs,
    )


async def run_steps(db: AsyncSession, run_id: str, org: UUID) -> list[Any]:
    return await AgentRunRepository().list_agent_steps(
        db, agent_run_id=UUID(run_id), organization_id=org
    )
