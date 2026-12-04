"""Shared fakes for the ``tool_loop`` grounding tests (R13-04): a scripted grounded LLM,
a verifier, an AI response policy repository, the grounded tool registry, and the runtime."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

from agent_tool_loop_support import CHUNK, DOC_A, ScriptedProvider, seed_cited_chunk
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.domains.agents.schemas import ToolCall, ToolEffectPolicy, ToolSpec, ToolSurface
from app.domains.agents.services import AgentRuntime, ToolRegistry
from app.domains.agents.services.tool_loop_answer import (
    NOT_FOUND_RESPONSE,
    ToolLoopFinalAnswer,
)
from app.domains.chat.services.answer_output import ParsedCitation
from app.domains.chat.services.aux_llm import AuxCallUsage
from app.domains.chat.services.grounded_answer_verifier import GroundedVerifierResult
from app.domains.chat.services.grounded_generation import GroundedAnswerGenerator
from app.domains.chat.services.llm_service import LLMAnswerResult

CHUNK_2 = "44444444-4444-4444-4444-444444444444"
DOC_2 = "55555555-5555-5555-5555-555555555555"
OTHER_CHUNK = "66666666-6666-6666-6666-666666666666"
OTHER_DOC = "77777777-7777-7777-7777-777777777777"
FAKE_CHUNK = "99999999-9999-9999-9999-999999999999"
OTHER_ORG_TEXT = "OTHER-ORGANIZATION-SECRET-PASSAGE"
PROVIDER_SECRET = "sk-provider-secret-detail"


def _llm_result(answer: str, *chunk_ids: str, not_found: bool = False) -> LLMAnswerResult:
    return LLMAnswerResult(
        answer=answer,
        not_found=not_found,
        citations=[ParsedCitation(chunk_id=chunk_id) for chunk_id in chunk_ids],
        model_name="gpt-final",
        prompt_tokens=200,
        completion_tokens=20,
        total_tokens=220,
        approximate_cost_usd=Decimal("0.004"),
        latency_ms=5,
        retry_count=0,
        used_fallback_parser=False,
        provider_key="openai",
        repair_usage=(
            AuxCallUsage(
                provider_key="openai",
                model_name="helper",
                prompt_tokens=8,
                completion_tokens=2,
                cost_usd=Decimal("0.0001"),
            ),
        ),
    )


class _Llm:
    def __init__(self, result: LLMAnswerResult | Exception) -> None:
        self.result = result
        self.prompts: list[str] = []

    async def generate_answer(self, **kwargs: Any) -> LLMAnswerResult:
        self.prompts.append(str(kwargs["prompt"]))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class _Verifier:
    def __init__(self, final_answer: str, unsupported: int) -> None:
        self.final_answer = final_answer
        self.unsupported = unsupported
        self.calls = 0

    async def verify(self, **_: Any) -> GroundedVerifierResult:
        self.calls += 1
        return GroundedVerifierResult(
            applied=True,
            verdict="partially_supported",
            verification_score=0.5,
            claim_count=2,
            supported_claim_count=1,
            partially_supported_claim_count=0,
            unsupported_claim_count=self.unsupported,
            unverifiable_claim_count=0,
            final_answer=self.final_answer,
            usage=AuxCallUsage(provider_key="openai", model_name="helper", prompt_tokens=30),
        )


class _PolicyRepository:
    def __init__(self, policy: Any = None) -> None:
        self.policy = policy

    async def get_active(self, _session: AsyncSession, *, organization_id: UUID) -> Any:
        del organization_id
        return self.policy


def _citation(chunk_id: str, document_id: str = DOC_A) -> dict[str, Any]:
    return {
        "document_id": document_id,
        "chunk_id": chunk_id,
        "filename": "Policy.pdf",
        "similarity_score": 0.8,
        "rerank_score": 0.9,
    }


def _registry(
    *,
    answer_citations: list[str] | None = None,
    answer_not_found: bool = False,
    read_ids: list[str] | None = None,
) -> ToolRegistry:
    cited = [CHUNK] if answer_citations is None else answer_citations

    async def answer(call: ToolCall, _principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del call
        return {
            "response": NOT_FOUND_RESPONSE if answer_not_found else "Two days a week.",
            "not_found": answer_not_found,
            "citations": [] if answer_not_found else [_citation(c) for c in cited],
            "confidence": {"score": 0.8, "category": "high"},
            "debug": {"provider_key": "openai", "usage": {"total_tokens": 40}},
        }

    async def compare(call: ToolCall, _principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del call
        return {
            "comparison": "Doc 2 allows three days.",
            "not_found": False,
            "citations": [_citation(CHUNK_2, DOC_2)],
        }

    async def read_chunks(call: ToolCall, _principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del call
        return {"items": [{"chunk_id": chunk_id} for chunk_id in (read_ids or [])]}

    async def search(call: ToolCall, _principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del call
        return {"total": 0, "items": []}

    registry = ToolRegistry()
    for name, handler in (
        ("answer_from_context", answer),
        ("compare_documents", compare),
        ("read_chunks", read_chunks),
        ("search_documents", search),
    ):
        registry.register_tool(
            spec=ToolSpec(
                name=name,
                description=f"Test tool {name} for grounding.",
                capability="documents.read",
                effect_policy=ToolEffectPolicy.read_only,
                required_roles=["viewer"],
                surfaces=[ToolSurface.api],
            ),
            handler=handler,
        )
    return registry


def _runtime(
    provider: ScriptedProvider,
    registry: ToolRegistry,
    llm: _Llm,
    *,
    verifier: _Verifier | None = None,
    policy: Any = None,
) -> AgentRuntime:
    final_answer = ToolLoopFinalAnswer(
        generator=GroundedAnswerGenerator(
            llm_service=llm,  # type: ignore[arg-type]
            grounded_verifier=verifier,  # type: ignore[arg-type]
        ),
        policy_repository=_PolicyRepository(policy),  # type: ignore[arg-type]
    )
    return AgentRuntime(
        registry=registry,
        tool_loop_provider_factory=provider.factory,
        tool_loop_final_answer=final_answer,
    )


async def _seed_second_chunk(db: AsyncSession, org: UUID, user: UUID) -> None:
    await seed_cited_chunk(
        db,
        organization_id=org,
        user_id=user,
        document_id=DOC_2,
        chunk_id=CHUNK_2,
        text="Doc 2: remote work is allowed three days a week.",
    )
