"""Grounded generation and verification over a fixed set of chunks (R13-04).

The agent ``tool_loop`` final answer goes through the same steps as the chat pipeline's
Generate and Verify stages, with the same services and rules (``grounded_rules``):

1. the answer prompt layout (``PromptService.build_prompt_layout``: retrieved text inside
   the untrusted-context boundary, the R12-04 cache layout and key, the R12-05 lean
   citation references);
2. one ``LLMService.generate_answer`` call (retries, provider fallback, and the R12-06
   repair of a malformed answer on the repair profile);
3. citation validation against the chunks (``CitationService``): a citation naming a chunk
   outside them is rejected; with ``require_model_citations`` an answer with no valid model
   citation is a not-found answer (no fallback to "every chunk");
4. confidence (``ConfidenceService``);
5. the grounded-answer verifier when the controls turn it on (unsupported claims removed,
   strict mode refuses weak or conflicting support);
6. the AI response policy post-generation check and disclaimer.

With a ``topic_guard`` the question and the chunks are checked before step 1 and the answer
after step 6, as in the chat (R19-05).

``finalize`` runs steps 3 to 6 on an answer that was already generated (a grounded tool's
output), so a draft is held to exactly the same rules. Nothing here logs answer or chunk
text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from app.application.ai_security.answer_topics import UNCHECKED_ANSWER as UNCHECKED
from app.application.ai_security.answer_topics import AnswerTopicGuard, TopicRefusal
from app.domains.ai.profile.schemas import ResolvedTaskProfile
from app.domains.ai_response_policy.services.policy_engine import (
    AiResponsePolicyEngine,
    EffectivePolicy,
    PolicyEvaluationResult,
)
from app.domains.chat.schemas.chat import ChatCitationResponse
from app.domains.chat.services.answer_output import ParsedCitation
from app.domains.chat.services.answer_sources import AnswerSources
from app.domains.chat.services.aux_llm import AuxCallUsage
from app.domains.chat.services.citation_service import (
    CitationContextChunk,
    CitationService,
    renumber_markers,
)
from app.domains.chat.services.confidence_service import (
    ConfidenceChunkSignal,
    ConfidenceResult,
    ConfidenceService,
)
from app.domains.chat.services.grounded_answer_verifier import (
    GroundedAnswerVerifier,
    GroundedVerifierResult,
    VerifierChunk,
)
from app.domains.chat.services.grounded_rules import (
    apply_verifier_result,
    normalize_generated_answer,
    post_check_answer,
)
from app.domains.chat.services.llm_service import LLMAnswerResult, LLMService
from app.domains.chat.services.prompt_service import PromptContextChunk, PromptService
from app.domains.chat.services.sentence_sources import (
    SentenceLink,
    SourceRange,
    place_links,
)
from app.domains.chat.services.sentence_support import SourceText
from app.domains.chat.services.trust_records import _build_verifier_citations
from app.domains.chat.services.untrusted_context import new_context_boundary

# Not-found reasons (``GroundedAnswer.reason``).
REASON_NO_CONTEXT = "no_context"
REASON_MODEL_NOT_FOUND = "model_not_found"
REASON_NO_VALID_CITATIONS = "no_valid_citations"
REASON_VERIFICATION_FAILED = "verification_failed"
REASON_POLICY_BLOCKED = "policy_blocked"
# R19-05: about a topic the organization keeps out of answers, or not possible to check.
REASON_RESTRICTED_TOPIC = "restricted_topic"
REASON_TOPIC_UNCHECKED = "topic_unchecked"


@dataclass(frozen=True)
class GroundedChunk:
    """One context chunk; ``text`` is untrusted document text."""

    document_id: str
    chunk_id: str
    filename: str
    page_number: int | None
    text: str
    similarity_score: float = 0.0
    rerank_score: float | None = None
    rerank_rank: int | None = None


@dataclass(frozen=True)
class VerificationControls:
    enabled: bool
    mode: str
    threshold: float


@dataclass
class GroundedAnswerRequest:
    question: str
    chunks: list[GroundedChunk]
    not_found_answer: str
    organization_id: UUID | None = None
    answer_profile: ResolvedTaskProfile | None = None
    repair_profile: ResolvedTaskProfile | None = None
    verifier_profile: ResolvedTaskProfile | None = None
    # ``None``: the verifier does not run; ``effective_policy`` ``None``: no post-check.
    verification: VerificationControls | None = None
    effective_policy: EffectivePolicy | None = None
    require_model_citations: bool = True
    # The restricted topics of the organization; one guard per question.
    topic_guard: AnswerTopicGuard | None = None


@dataclass
class GroundedAnswer:
    answer: str
    not_found: bool
    confidence: ConfidenceResult
    reason: str | None = None
    citations: list[ChatCitationResponse] = field(default_factory=list)
    # Where the sentences stand in ``answer``, with their chunks; ``None``: not known.
    source_ranges: tuple[SourceRange, ...] | None = ()
    citation_validation_score: float = 1.0
    invalid_citation_count: int = 0
    # No model citation was valid and every chunk is cited instead (only without
    # ``require_model_citations``).
    citation_fallback_used: bool = False
    verification_failed: bool = False
    verifier_result: GroundedVerifierResult | None = None
    policy_result: PolicyEvaluationResult | None = None
    llm_result: LLMAnswerResult | None = None
    # Why a restricted topic withheld the answer; detector ids only.
    topic_refusal: TopicRefusal | None = None
    # Helper-model calls (verifier) made for this answer; the generation is ``llm_result``.
    aux_usage: list[AuxCallUsage] = field(default_factory=list)


def answer_sources(chunks: list[GroundedChunk]) -> AnswerSources:
    return AnswerSources([SourceText(chunk.chunk_id, chunk.text) for chunk in chunks])


class GroundedAnswerGenerator:
    def __init__(
        self,
        *,
        prompt_service: PromptService | None = None,
        llm_service: LLMService | None = None,
        citation_service: CitationService | None = None,
        confidence_service: ConfidenceService | None = None,
        grounded_verifier: GroundedAnswerVerifier | None = None,
        policy_engine: AiResponsePolicyEngine | None = None,
    ) -> None:
        self._prompts = prompt_service or PromptService()
        self._llm = llm_service or LLMService()
        self._citations = citation_service or CitationService()
        self._confidence = confidence_service or ConfidenceService()
        self._verifier = grounded_verifier or GroundedAnswerVerifier()
        self._policy = policy_engine or AiResponsePolicyEngine()

    async def generate(self, request: GroundedAnswerRequest) -> GroundedAnswer:
        """Generate and verify an answer from ``request.chunks`` only. Provider errors
        (``LLMServiceError``) propagate; the caller reports them safely."""
        if not request.chunks:
            return self._not_found(request, REASON_NO_CONTEXT)
        refused = await self._topic_refusal(
            request, [request.question], "question"
        ) or await self._topic_refusal(request, [chunk.text for chunk in request.chunks], "context")
        if refused is not None:
            return refused
        layout = self._prompts.build_prompt_layout(
            question=request.question,
            not_found_answer=request.not_found_answer,
            organization_id=request.organization_id,
            chunks=[
                PromptContextChunk(
                    document_id=chunk.document_id,
                    chunk_id=chunk.chunk_id,
                    filename=chunk.filename,
                    page_number=chunk.page_number,
                    text=chunk.text,
                    similarity_score=chunk.similarity_score,
                    rerank_score=chunk.rerank_score,
                    rerank_rank=chunk.rerank_rank,
                )
                for chunk in request.chunks
            ],
        )
        repair = (
            {"repair_profile": request.repair_profile} if request.repair_profile is not None else {}
        )
        llm_result = await self._llm.generate_answer(
            prompt=layout.prompt,
            resolved_profile=request.answer_profile,
            **repair,
            **layout.llm_kwargs(),
        )
        answer, not_found = normalize_generated_answer(
            llm_result.answer,
            model_not_found=llm_result.not_found,
            not_found_answer=request.not_found_answer,
        )
        if not_found:
            result = self._not_found(request, REASON_MODEL_NOT_FOUND)
            result.llm_result = llm_result
            return result
        citations = llm_result.citations
        sources = None
        if llm_result.source_marks is not None:
            sources = answer_sources(request.chunks)
            marked = sources.read_marks(answer, llm_result.source_marks, citations)
            # Markers complete a citation list, they do not replace a missing one.
            known = {chunk.chunk_id for chunk in request.chunks}
            if any(citation.chunk_id in known for citation in citations):
                citations = marked
        result = await self.finalize(
            request, answer=answer, model_citations=citations, sources=sources
        )
        result.llm_result = llm_result
        return result

    async def finalize(
        self,
        request: GroundedAnswerRequest,
        *,
        answer: str,
        model_citations: list[ParsedCitation],
        sources: AnswerSources | None = None,
    ) -> GroundedAnswer:
        """Validate, score, verify, and post-check an answer generated from the chunks.
        ``sources`` holds its source markers, when the prompt asked for them."""
        if not request.chunks:
            return self._not_found(request, REASON_NO_CONTEXT)
        citation_result = self._citations.build_citations(
            not_found=False,
            answer=answer,
            retrieved_chunks=_citation_chunks(request.chunks),
            model_citations=model_citations,
            question=request.question,
        )
        if sources is None:
            answer = renumber_markers(answer, citation_result.marker_numbers)
        if request.require_model_citations and citation_result.accepted_model_citation_count == 0:
            # The loop cannot answer from model memory: no valid chunk citation, no answer.
            result = self._not_found(request, REASON_NO_VALID_CITATIONS)
            result.invalid_citation_count = citation_result.invalid_chunk_id_count
            return result
        signals = _signals(request.chunks)
        result = GroundedAnswer(
            answer=answer,
            not_found=False,
            citations=list(citation_result.citations),
            citation_validation_score=citation_result.validation_score,
            invalid_citation_count=citation_result.invalid_chunk_id_count,
            citation_fallback_used=citation_result.used_fallback,
            confidence=self._confidence.score(
                chunks=signals,
                citation_count=len(citation_result.citations),
                citation_validation_score=citation_result.validation_score,
                not_found_signal=False,
            ),
        )
        await self._verify(request, result, signals)
        links = self._links(result, sources)
        self._post_check(request, result)
        if not result.not_found:
            refused = await self._topic_refusal(request, [result.answer], "answer")
            if refused is not None:
                refused.aux_usage = result.aux_usage
                return refused
            result.source_ranges = place_links(result.answer, links) if links is not None else None
        return result

    @staticmethod
    def _links(
        result: GroundedAnswer, sources: AnswerSources | None
    ) -> tuple[SentenceLink, ...] | None:
        if sources is None:
            return None
        verifier = result.verifier_result
        return sources.link(
            result.answer,
            claims=verifier.claims if verifier is not None and verifier.applied else [],
            cited=[citation.chunk_id for citation in result.citations],
        )

    async def _topic_refusal(
        self, request: GroundedAnswerRequest, texts: list[str], stage: str
    ) -> GroundedAnswer | None:
        """The answer that replaces one about a restricted topic, or one nobody could check."""
        guard = request.topic_guard
        refusal = await guard.check(texts, stage=stage) if guard is not None else None
        if refusal is None:
            return None
        policy = request.effective_policy
        message = policy.refusal_message if policy is not None else None
        result = self._not_found(
            request, REASON_RESTRICTED_TOPIC if refusal.matched else REASON_TOPIC_UNCHECKED
        )
        result.answer = (message or request.not_found_answer) if refusal.matched else UNCHECKED
        result.topic_refusal = refusal
        return result

    async def _verify(
        self,
        request: GroundedAnswerRequest,
        result: GroundedAnswer,
        signals: list[ConfidenceChunkSignal],
    ) -> None:
        controls = request.verification
        if result.not_found or controls is None or not controls.enabled:
            return
        mode: Literal["strict", "standard"] = "strict" if controls.mode == "strict" else "standard"
        verified = await self._verifier.verify(
            answer=result.answer,
            chunks=[
                VerifierChunk(
                    chunk_id=chunk.chunk_id,
                    text=chunk.text,
                    similarity_score=chunk.similarity_score,
                )
                for chunk in request.chunks
            ],
            citations=_build_verifier_citations(result.citations),
            mode=mode,
            threshold=controls.threshold,
            resolved_profile=request.verifier_profile,
            context_boundary=new_context_boundary(),
        )
        if verified.usage is not None:
            result.aux_usage.append(verified.usage)
        result.verifier_result = verified
        outcome = apply_verifier_result(
            verified,
            mode=mode,
            threshold=controls.threshold,
            not_found_answer=request.not_found_answer,
        )
        if verified.applied:
            result.answer = outcome.answer
        result.verification_failed = outcome.verification_failed
        if outcome.not_found:
            self._refuse(request, result, REASON_VERIFICATION_FAILED, signals)
        elif verified.applied and not outcome.verification_failed:
            result.confidence = self._confidence.score(
                chunks=signals,
                citation_count=len(result.citations),
                citation_validation_score=result.citation_validation_score,
                citation_support_score_override=verified.aggregate_support_score,
                not_found_signal=False,
                verification_support_score=verified.aggregate_support_score,
            )

    def _post_check(self, request: GroundedAnswerRequest, result: GroundedAnswer) -> None:
        policy = request.effective_policy
        if policy is None:
            return
        check = post_check_answer(
            self._policy,
            policy,
            answer=result.answer,
            not_found=result.not_found,
            confidence_score=result.confidence.score,
            citation_count=len(result.citations),
            stale_source_count=0,
            not_found_answer=request.not_found_answer,
        )
        result.policy_result = check.result
        result.answer = check.answer
        if check.blocked:
            result.not_found = True
            result.reason = REASON_POLICY_BLOCKED
            result.citations = []

    def _refuse(
        self,
        request: GroundedAnswerRequest,
        result: GroundedAnswer,
        reason: str,
        signals: list[ConfidenceChunkSignal],
    ) -> None:
        result.answer = request.not_found_answer
        result.not_found = True
        result.reason = reason
        result.citations = []
        result.confidence = self._not_found_confidence(signals)

    def _not_found(self, request: GroundedAnswerRequest, reason: str) -> GroundedAnswer:
        return GroundedAnswer(
            answer=request.not_found_answer,
            not_found=True,
            reason=reason,
            confidence=self._not_found_confidence(_signals(request.chunks)),
        )

    def _not_found_confidence(self, signals: list[ConfidenceChunkSignal]) -> ConfidenceResult:
        return self._confidence.score(
            chunks=signals,
            citation_count=0,
            citation_validation_score=1.0,
            not_found_signal=True,
        )


def _signals(chunks: list[GroundedChunk]) -> list[ConfidenceChunkSignal]:
    return [
        ConfidenceChunkSignal(
            similarity_score=chunk.similarity_score, rerank_score=chunk.rerank_score
        )
        for chunk in chunks
    ]


def _citation_chunks(chunks: list[GroundedChunk]) -> list[CitationContextChunk]:
    return [
        CitationContextChunk(
            document_id=UUID(chunk.document_id),
            chunk_id=UUID(chunk.chunk_id),
            filename=chunk.filename,
            page_number=chunk.page_number,
            text=chunk.text,
            similarity_score=chunk.similarity_score,
            rerank_score=chunk.rerank_score,
            rerank_rank=chunk.rerank_rank,
        )
        for chunk in chunks
    ]
