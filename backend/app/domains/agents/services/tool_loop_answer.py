"""Final answer of a ``tool_loop`` run (R13-04).

The run's answer goes through the chat pipeline's grounded generation and verification
(``GroundedAnswerGenerator``: prompt layout and caching, repair, citation validation,
confidence, grounded-answer verifier, AI response policy post-check), fed only with the
chunks the run retrieved (``RunEvidence``):

- the chunk text is reloaded by ID under the run's organization, from active index
  versions of indexed documents the principal may ``cite``; a chunk that is gone or no
  longer accessible is dropped (fails closed);
- when the only evidence is one grounded tool answer, or a budget stopped the run, that
  answer is not generated again: it is validated and verified against its cited chunks (a
  budget stop without a usable grounded answer is a not-found answer); a tool answer whose
  model citations were all invalid (``citation_fallback_used``) is never kept;
- otherwise one new generation answers the run's question from all of the evidence
  (at most ``AGENT_FINAL_ANSWER_MAX_CHUNKS`` chunks, in the order the run found them);
- an answer without a valid chunk citation becomes a not-found answer, so the loop never
  answers from model memory.

Verification follows the environment flag and the organization's AI response policy (the
policy can force it on); the RAG profile and plan stage gates of chat are not applied.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.answer_topics import load_answer_guard, topic_grounding
from app.application.chat.citation_places import with_places
from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.core.config import settings
from app.domains.agents.schemas import AgentRuntimeMode
from app.domains.agents.services.document_access import filter_authorized_documents
from app.domains.agents.services.tool_loop_evidence import (
    GROUNDED_TOOLS,
    EvidenceChunk,
    GroundedDraft,
    RunEvidence,
    answer_key,
)
from app.domains.ai.profile.schemas import ResolvedTaskProfile, TaskType
from app.domains.ai.profile.service import (
    resolve_task_profile_cached,
    resolve_utility_profile_cached,
)
from app.domains.ai_response_policy.repositories.ai_response_policy import (
    AiResponsePolicyRepository,
)
from app.domains.ai_response_policy.services.policy_engine import (
    AiResponsePolicyEngine,
    EffectivePolicy,
)
from app.domains.ai_security.schemas.activity import as_uuid
from app.domains.chat.schemas.chat import ChatCitationResponse
from app.domains.chat.services.answer_output import ParsedCitation
from app.domains.chat.services.aux_stage_routing import profile_for_stage
from app.domains.chat.services.grounded_generation import (
    GroundedAnswer,
    GroundedAnswerGenerator,
    GroundedAnswerRequest,
    GroundedChunk,
    VerificationControls,
    answer_sources,
)
from app.domains.chat.services.grounded_rules import resolve_grounded_verification_controls
from app.domains.chat.services.sentence_sources import numbered
from app.domains.documents.repositories.chunk_reads import ChunkReadRepository
from app.models.enums import DocumentStatus

NOT_FOUND_RESPONSE = "I could not find this information in the accessible document context."
SOURCE_TOOL_ANSWER = "tool_answer"
SOURCE_FINAL_GENERATION = "final_generation"
REASON_NO_EVIDENCE = "no_evidence"
REASON_BUDGET_REACHED = "budget_reached"


@dataclass
class FinalAnswer:
    mode: AgentRuntimeMode
    output: dict[str, Any]
    total_tokens: int = 0
    cost_usd: Decimal = Decimal("0")


def not_found_output(mode: AgentRuntimeMode, reason: str) -> dict[str, Any]:
    return {
        answer_key(mode): NOT_FOUND_RESPONSE,
        "not_found": True,
        "citations": [],
        "confidence": {},
        "grounding": {"reason": reason},
    }


@dataclass
class _AnswerConfig:
    answer_profile: ResolvedTaskProfile
    utility_profile: ResolvedTaskProfile
    policy: EffectivePolicy


class ToolLoopFinalAnswer:
    def __init__(
        self,
        *,
        generator: GroundedAnswerGenerator | None = None,
        chunk_repository: ChunkReadRepository | None = None,
        policy_repository: AiResponsePolicyRepository | None = None,
        policy_engine: AiResponsePolicyEngine | None = None,
    ) -> None:
        self._policy_engine = policy_engine or AiResponsePolicyEngine()
        self._generator = generator or GroundedAnswerGenerator(policy_engine=self._policy_engine)
        self._chunks = chunk_repository or ChunkReadRepository()
        self._policies = policy_repository or AiResponsePolicyRepository()

    async def build(
        self,
        *,
        session: AsyncSession,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        question: str,
        mode: AgentRuntimeMode,
        evidence: RunEvidence,
        budget_reached: bool,
    ) -> FinalAnswer:
        """The run's final answer. Provider errors propagate; the loop reports them."""
        if not evidence.chunks:
            return FinalAnswer(mode=mode, output=not_found_output(mode, REASON_NO_EVIDENCE))
        draft = evidence.draft(budget_reached=budget_reached)
        if draft is None and budget_reached:
            # A budget stop never starts a new generation.
            return FinalAnswer(mode=mode, output=not_found_output(mode, REASON_BUDGET_REACHED))
        if draft is not None:
            mode = GROUNDED_TOOLS[draft.tool_name][0]
            wanted = [evidence.chunks[chunk_id] for chunk_id in draft.chunk_ids]
        else:
            wanted = list(evidence.chunks.values())[: settings.agent_final_answer_max_chunks]
        chunks = await self._load_chunks(
            session, principal=principal, organization_id=organization_id, wanted=wanted
        )
        config = await self._config(session, organization_id=organization_id)
        request = self._request(
            question=question, chunks=chunks, organization_id=organization_id, config=config
        )
        request.topic_guard = await load_answer_guard(
            session, organization_id, user_id=as_uuid(principal.user_id)
        )
        if draft is not None:
            # The tool checked its own question and context, the guard of this run the answer.
            result = await self._generator.finalize(
                request,
                answer=str(draft.output.get(answer_key(mode), "")),
                model_citations=_draft_citations(draft),
                # The tool took the markers out; the verifier and the words remain.
                sources=answer_sources(chunks) if settings.chat_sentence_sources_enabled else None,
            )
            result.citations = await with_places(
                session, organization_id=organization_id, citations=result.citations
            )
            return final_output(mode, result, SOURCE_TOOL_ANSWER, debug=draft.output.get("debug"))
        result = await self._generator.generate(request)
        result.citations = await with_places(
            session, organization_id=organization_id, citations=result.citations
        )
        return final_output(
            mode,
            result,
            SOURCE_FINAL_GENERATION,
            debug=_generation_debug(result, config.answer_profile),
        )

    @property
    def generator(self) -> GroundedAnswerGenerator:
        return self._generator

    async def grounded_request(
        self,
        session: AsyncSession,
        *,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        question: str,
        wanted: list[EvidenceChunk],
        checked: bool,
    ) -> GroundedAnswerRequest:
        """A request on the ``wanted`` chunks the principal may cite now (agent workflows).

        ``checked=False`` is for a draft whose claims and policy are checked in a later step.
        """
        chunks = await self._load_chunks(
            session, principal=principal, organization_id=organization_id, wanted=wanted
        )
        config = await self._config(session, organization_id=organization_id)
        request = self._request(
            question=question, chunks=chunks, organization_id=organization_id, config=config
        )
        request.topic_guard = await load_answer_guard(
            session, organization_id, user_id=as_uuid(principal.user_id)
        )
        if not checked:
            request.verification = None
            request.effective_policy = None
        return request

    async def _load_chunks(
        self,
        session: AsyncSession,
        *,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        wanted: list[EvidenceChunk],
    ) -> list[GroundedChunk]:
        pairs = await self._chunks.get_chunks_with_documents(
            session,
            organization_id=organization_id,
            chunk_ids=[UUID(chunk.chunk_id) for chunk in wanted],
            index_versions=settings.active_index_versions,
        )
        documents = list(
            {
                document.id: document
                for _, document in pairs
                if document.status == DocumentStatus.indexed.value
            }.values()
        )
        allowed = await filter_authorized_documents(
            session,
            principal=principal,
            organization_id=organization_id,
            documents=documents,
            action=Action.cite,
        )
        allowed_ids = {document.id for document in allowed}
        scores = {chunk.chunk_id: chunk for chunk in wanted}
        return [
            GroundedChunk(
                document_id=str(document.id),
                chunk_id=str(chunk.id),
                filename=document.filename,
                page_number=chunk.page_number,
                text=chunk.text,
                similarity_score=scores[str(chunk.id)].similarity_score,
                rerank_score=scores[str(chunk.id)].rerank_score,
            )
            for chunk, document in pairs
            if document.id in allowed_ids
        ]

    async def _config(self, session: AsyncSession, *, organization_id: UUID) -> _AnswerConfig:
        answer_profile = await resolve_task_profile_cached(
            session, organization_id=organization_id, task_type=TaskType.agentic
        )
        utility_profile = await resolve_utility_profile_cached(
            session, organization_id=organization_id, chat_profile=answer_profile
        )
        org_policy = await self._policies.get_active(session, organization_id=organization_id)
        return _AnswerConfig(
            answer_profile=answer_profile,
            utility_profile=utility_profile,
            policy=self._policy_engine.resolve(org_policy),
        )

    @staticmethod
    def _request(
        *,
        question: str,
        chunks: list[GroundedChunk],
        organization_id: UUID,
        config: _AnswerConfig,
    ) -> GroundedAnswerRequest:
        enabled, mode, threshold = resolve_grounded_verification_controls(
            effective_policy=config.policy, rag_profile=None
        )

        def aux(stage: str) -> ResolvedTaskProfile | None:
            return profile_for_stage(
                stage,
                chat=config.answer_profile,
                utility=config.utility_profile,
                overrides=settings.aux_stage_task_types,
            )

        return GroundedAnswerRequest(
            question=question,
            chunks=chunks,
            not_found_answer=NOT_FOUND_RESPONSE,
            organization_id=organization_id,
            answer_profile=config.answer_profile,
            repair_profile=aux("repair"),
            verifier_profile=aux("verifier"),
            verification=VerificationControls(enabled=enabled, mode=mode, threshold=threshold),
            effective_policy=config.policy,
            require_model_citations=True,
        )


def _draft_citations(draft: GroundedDraft) -> list[ParsedCitation]:
    # Only the chunk ID is trusted; file and page are joined back from the reloaded chunk.
    return [ParsedCitation(chunk_id=chunk_id) for chunk_id in draft.chunk_ids]


def _citation_payload(citation: ChatCitationResponse) -> dict[str, Any]:
    return {
        "document_id": citation.document_id,
        "chunk_id": citation.chunk_id,
        "filename": citation.filename,
        "page_number": citation.page_number,
        "score": citation.score,
        "similarity_score": citation.similarity_score,
        "rerank_score": citation.rerank_score,
        "rerank_rank": citation.rerank_rank,
        "source_section": citation.source_section,
        "snippet": citation.text_snippet,
        "start_offset": citation.start_offset,
        "end_offset": citation.end_offset,
    }


def _generation_debug(result: GroundedAnswer, profile: ResolvedTaskProfile) -> dict[str, Any]:
    llm = result.llm_result
    tokens, cost = answer_usage(result)
    return {
        "llm_model": llm.model_name if llm is not None else None,
        "provider_key": llm.provider_key if llm is not None else None,
        "provider_type": profile.provider_type,
        "usage": {"total_tokens": tokens, "total_cost_usd": str(cost)},
    }


def answer_usage(result: GroundedAnswer) -> tuple[int, Decimal]:
    tokens = 0
    cost = Decimal("0")
    llm = result.llm_result
    if llm is not None:
        tokens += llm.total_tokens
        cost += Decimal(str(llm.approximate_cost_usd))
        for usage in llm.repair_usage:
            tokens += usage.total_tokens
            cost += usage.cost_usd or Decimal("0")
    for usage in result.aux_usage:
        tokens += usage.total_tokens
        cost += usage.cost_usd or Decimal("0")
    return tokens, cost


def final_output(
    mode: AgentRuntimeMode, result: GroundedAnswer, source: str, *, debug: Any
) -> FinalAnswer:
    tokens, cost = answer_usage(result)
    failure = result.verifier_result.failure if result.verifier_result is not None else None
    sentence_sources = numbered(
        result.source_ranges, [citation.chunk_id for citation in result.citations]
    )
    output: dict[str, Any] = {
        answer_key(mode): result.answer,
        "not_found": result.not_found,
        "citations": [_citation_payload(citation) for citation in result.citations],
        "sentence_sources": None
        if sentence_sources is None
        else [item.model_dump() for item in sentence_sources],
        "confidence": {
            "score": result.confidence.score,
            "category": result.confidence.category,
            "explanation": asdict(result.confidence.explanation),
        },
        "grounding": {
            "source": source,
            "reason": result.reason,
            "invalid_citation_count": result.invalid_citation_count,
            "verification_failed": result.verification_failed,
            # Set when the verifier gave no verdict (strict mode then refused the answer).
            **({"verification_degraded": failure} if failure is not None else {}),
            "policy_blocked": bool(result.policy_result and result.policy_result.blocked),
            **topic_grounding(result.topic_refusal),
        },
    }
    if isinstance(debug, dict):
        output["debug"] = debug
    return FinalAnswer(mode=mode, output=output, total_tokens=tokens, cost_usd=cost)
