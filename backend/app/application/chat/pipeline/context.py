"""State of one chat run, passed through every pipeline stage (R05-01).

The fields are exactly the locals of the pre-pipeline ``query_chat``, grouped by phase.
Later packages add fields only directly after their anchor comment (plan section 4.1).
"""

import asyncio
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from app.application.ai_security.answer_topics import AnswerTopicGuard
from app.application.chat.pipeline.cache_state import CacheState
from app.application.chat.pipeline.controls import _NOT_FOUND_ANSWER
from app.application.chat.pipeline.deps import ChatPipelineDeps
from app.application.chat.pipeline.depth_state import DepthState
from app.application.chat.pipeline.events import ActivityStepEmitter, ChatEvent, Emitter
from app.application.chat.pipeline.history_state import HistoryState
from app.application.chat.pipeline.ledger import TokenLedger
from app.application.chat.pipeline.sessions import ChatSessionScope
from app.application.chat.pipeline.snapshots import PromptVersionSnapshot, RagProfileSnapshot
from app.application.chat.pipeline.stage_gates import StageGate
from app.application.chat.pipeline.stream_state import StreamState
from app.auth.models import AuthenticatedPrincipal
from app.core.safety_guardrails import InjectionCheckResult
from app.domains.ai.profile.schemas import ResolvedTaskProfile
from app.domains.ai_response_policy.services.policy_engine import EffectivePolicy
from app.domains.ai_response_policy.services.policy_engine import (
    PolicyEvaluationResult as AiPolicyEvaluationResult,
)
from app.domains.ai_security.content.engine import DetectorSpec
from app.domains.ai_security.schemas.activity import ActivityEventPayload
from app.domains.chat.schemas.chat import ChatCitationResponse, ChatQueryRequest
from app.domains.chat.schemas.related_sources import RelatedSourcesRecord
from app.domains.chat.schemas.trust_metadata import (
    AnswerTrustMetadataResponse,
    StageDegradationRecord,
)
from app.domains.chat.services.answer_critic_service import CriticResult
from app.domains.chat.services.answer_mode_service import AnswerModeResult
from app.domains.chat.services.answer_planner_service import PlannerResult
from app.domains.chat.services.answer_refiner_service import RefinerResult
from app.domains.chat.services.answer_sources import AnswerSources
from app.domains.chat.services.citation_service import CitationBuildResult
from app.domains.chat.services.confidence_service import (
    ConfidenceChunkSignal,
    ConfidenceExplanation,
)
from app.domains.chat.services.conflict_detection_service import ConflictDetectionResult
from app.domains.chat.services.context_injection_scan import ContextInjectionScanResult
from app.domains.chat.services.context_packer_service import ContextPackResult
from app.domains.chat.services.graph_retrieval_service import GraphRetrievalResult
from app.domains.chat.services.grounded_answer_verifier import GroundedVerifierResult
from app.domains.chat.services.llm_service import LLMAnswerResult
from app.domains.chat.services.parallel_retrieval_optimizer import ParallelRetrievalResult
from app.domains.chat.services.parent_context_expansion_service import ParentExpansionResult
from app.domains.chat.services.prompt_cache import PromptLayout
from app.domains.chat.services.query_embedding_cache import CachedEmbedding
from app.domains.chat.services.query_rewriting_service import QueryRewritingResult
from app.domains.chat.services.rerank_service import RerankDiagnostics, RerankResult, RerankSettings
from app.domains.chat.services.retrieval_strategy_router import RetrievalRouteResult
from app.domains.chat.services.retrieved_chunk import RetrievedChunk
from app.domains.chat.services.sentence_sources import (
    SentenceLink,
    SourceRange,
)
from app.domains.chat.services.source_freshness_service import DocumentTrustData
from app.domains.chat.services.source_scope_service import ResolvedSourceScope
from app.domains.chat.services.table_retrieval_service import TableBoostResult
from app.domains.chat.services.tool_orchestrator import ToolOrchestrationResult
from app.domains.chat.services.untrusted_context import new_context_boundary
from app.domains.verified_answers.services.shortcut_matcher import VerifiedAnswerMatch
from app.models.chat import ChatMessage

NOT_FOUND_ANSWER = _NOT_FOUND_ANSWER


def no_conflict() -> ConflictDetectionResult:
    """Nothing was looked for."""
    return ConflictDetectionResult(
        conflict_detected=False,
        agreement_level="full",
    )


@dataclass
class RequestState:
    payload: ChatQueryRequest
    principal: AuthenticatedPrincipal
    transport: str
    request_id: str | None
    user_id: UUID
    organization_id: UUID
    user_roles: list[str]


@dataclass
class RunIds:
    """Ids fixed for one run (R05-02). The assistant message id is pre-assigned; the chat
    session id is pre-assigned for a new session (the row is written by stage 10) or set
    by stage 1 once an existing session passed the ownership check."""

    assistant_message_id: UUID = field(default_factory=uuid4)
    chat_session_id: UUID | None = None
    new_chat_session: bool = False


@dataclass
class ScopeState:
    explicit_document_ids: list[UUID] | None = None
    source_scope_result: ResolvedSourceScope | None = None
    document_ids: list[UUID] | None = None


@dataclass
class ConfigState:
    # The token profile in force (``app.core.token_profile``), set by the resolve_config stage.
    token_profile: str | None = None
    injection_check: InjectionCheckResult | None = None
    ai_policy_collection_id: UUID | None = None
    ai_effective_policy: EffectivePolicy | None = None
    ai_pre_result: AiPolicyEvaluationResult | None = None
    answer_mode_result: AnswerModeResult | None = None
    scope_inventory_requested: bool = False
    answer_prompt_version: PromptVersionSnapshot | None = None
    answer_prompt_template: str | None = None
    rag_profile: RagProfileSnapshot | None = None
    rag_profile_source: str = "system_default"
    rerank_settings: RerankSettings | None = None
    chat_profile: ResolvedTaskProfile | None = None
    # R12-02: helper-model profile for auxiliary stages (the chat profile when none is set).
    utility_profile: ResolvedTaskProfile | None = None
    # R12-03: the reranker adapter profile (``None``: the listwise LLM reranker).
    rerank_profile: ResolvedTaskProfile | None = None
    pcr_enabled: bool = False
    pcr_mode: str = "high_risk_only"
    pcr_high_risk: frozenset[str] = frozenset()
    routing_enabled: bool = False
    planner_result: PlannerResult | None = None
    route_result: RetrievalRouteResult | None = None
    orchestration_result: ToolOrchestrationResult | None = None
    tool_policy_disabled: frozenset[str] = frozenset()
    detected_language: str | None = None
    answer_language_used: str | None = None
    query_rewrite_preview_enabled: bool = False
    query_rewrite_result: QueryRewritingResult | None = None
    # 0.9.0 B2 (R09-09): plan stage limits over org-resolved flags, profile, and policy;
    # ``None`` until resolve_config ran (``stage_gates.gate_for`` then resolves from env).
    stage_gate: StageGate | None = None
    # The organisation's plan key for usage metadata and cost metrics (``plan_lookup``).
    plan_key: str | None = None
    # 1.9.0 (R19-05): topics that block an answer; empty unless the inline guard is on.
    answer_topics: tuple[DetectorSpec, ...] = ()
    topic_guard: AnswerTopicGuard | None = None
    # R19-07: answers shown in Rudix are checked like content that leaves it, and what the
    # check of this one found.
    guard_answer: bool = False
    checked_answer: ActivityEventPayload | None = None

    @property
    def blocked(self) -> bool:
        """The question was refused by the injection guard or the AI policy topic check."""
        injection = self.injection_check is not None and self.injection_check.blocked
        policy = self.ai_pre_result is not None and self.ai_pre_result.blocked
        return injection or policy

    @property
    def injection_blocked(self) -> bool:
        return self.injection_check is not None and self.injection_check.blocked


@dataclass
class RetrievalState:
    embedding_model: str | None = None
    final_top_k: int = 0
    rerank_applied: bool = False
    retrieval_top_k: int = 0
    retrieval_queries: list[str] = field(default_factory=list)
    graph_enabled: bool = False
    retrieved_chunks: list[RetrievedChunk] = field(default_factory=list)
    selected_chunks: list[RetrievedChunk] = field(default_factory=list)
    embedding_prompt_tokens: int = 0
    hybrid_retrieval_enabled: bool = False
    hybrid_vector_hit_count: int = 0
    hybrid_keyword_hit_count: int = 0
    hybrid_exact_match_tokens: list[str] = field(default_factory=list)
    graph_context_result: GraphRetrievalResult = field(default_factory=GraphRetrievalResult)
    parallel_result: ParallelRetrievalResult | None = None
    rerank_result: RerankResult | None = None
    # The document ids the search was limited to (``None``: the whole organization).
    search_document_ids: list[UUID] | None = None
    # Rows the freshness rules read, reused by the OCR rules.
    trust_docs: list[Any] = field(default_factory=list)
    freshness_trust_map: dict[str, DocumentTrustData] = field(default_factory=dict)
    freshness_stale_ids: frozenset[str] = frozenset()
    freshness_stale_threshold_days: int | None = None
    freshness_filter_enabled: bool = False
    freshness_excluded_count: int = 0
    freshness_boosted_count: int = 0
    freshness_stale_count: int = 0
    freshness_unreviewed_count: int = 0
    freshness_deprecated_count: int = 0
    freshness_draft_count: int = 0
    freshness_all_excluded_fallback: bool = False
    table_boost_enabled: bool = False
    table_boost_applied: bool = False
    table_boost_count: int = 0
    table_chunk_count: int = 0
    table_query_detected: bool = False
    table_boost_result: TableBoostResult | None = None
    ocr_docs: list[Any] = field(default_factory=list)
    ocr_quality_map: dict[str, str] = field(default_factory=dict)
    ocr_quality_downranking_enabled: bool = False
    ocr_low_confidence_chunk_count: int = 0
    parent_expansion_result: ParentExpansionResult | None = None
    parent_context_map: dict[str, str] = field(default_factory=dict)
    parent_context_expansion_enabled: bool = False
    parent_context_child_hit_count: int = 0
    parent_context_expanded_count: int = 0
    parent_context_tokens_used: int = 0
    context_pack_result: ContextPackResult | None = None
    context_packing_rejected_count: int = 0
    # R14-09: related-document expansion after rerank; ``None`` when it did not run.
    related_sources: RelatedSourcesRecord | None = None
    conflict_detection_enabled: bool = False
    conflict_detection_applied: bool = False
    conflict_detection_latency_ms: int = 0
    conflict_detection_result: ConflictDetectionResult = field(default_factory=no_conflict)


@dataclass
class GenerationState:
    prompt: str = ""
    # R12-04: the answer prompt as sent (``prompt`` is its user part); ``None`` before the
    # generate stage and for guidance answers.
    prompt_layout: PromptLayout | None = None
    answer: str = NOT_FOUND_ANSWER
    not_found: bool = False
    citations: list[ChatCitationResponse] = field(default_factory=list)
    citation_result: CitationBuildResult | None = None
    # The checked source markers of the generated answer, its sentences with their chunks,
    # and where those stand in the final answer. ``None``: not known (no marker prompt).
    sources: AnswerSources | None = None
    sentence_links: tuple[SentenceLink, ...] | None = None
    source_ranges: tuple[SourceRange, ...] | None = None
    llm_result: LLMAnswerResult | None = None
    # True when the grounded path reached generation (``not not_found`` after packing).
    answer_block_ran: bool = False
    # True when the single LLM call ran (tree search did not select a candidate).
    llm_call_ran: bool = False
    # True once generation.started and the running drafting step were emitted.
    drafting_started: bool = False
    llm_prompt_tokens: int = 0
    llm_completion_tokens: int = 0
    llm_model: str | None = None
    llm_provider: str | None = None
    llm_fallback_used: bool = False
    llm_fallback_from: str | None = None
    llm_fallback_to: str | None = None
    llm_fallback_reason: str | None = None
    llm_retry_count: int | None = None
    llm_cost_usd: Decimal | None = None
    llm_latency_ms: int = 0


@dataclass
class VerificationState:
    citation_validation_failed: bool = False
    verification_failed: bool = False
    grounded_verifier_result: GroundedVerifierResult | None = None
    grounded_verification_enabled: bool = False
    grounded_verification_mode: str | None = None
    grounded_verification_threshold: float | None = None
    freshness_multiplier: float = 1.0
    ocr_quality_multiplier: float = 1.0
    conflict_multiplier: float = 1.0
    confidence_signals: list[ConfidenceChunkSignal] = field(default_factory=list)
    confidence_score: float = 0.0
    confidence_category: str = "low"
    confidence_explanation: ConfidenceExplanation | None = None
    critic_result: CriticResult | None = None
    refiner_result: RefinerResult | None = None
    ai_policy_result: AiPolicyEvaluationResult = field(default_factory=AiPolicyEvaluationResult)


@dataclass
class PersistState:
    answer_latency_ms: int = 0
    rerank_diagnostics: RerankDiagnostics | None = None
    retrieval_diagnostics_payload: dict[str, Any] = field(default_factory=dict)
    assistant_message: ChatMessage | None = None
    trust_metadata: AnswerTrustMetadataResponse | None = None
    response_citations: list[ChatCitationResponse] = field(default_factory=list)


@dataclass
class ChatContext:
    request: RequestState
    deps: ChatPipelineDeps
    emitter: Emitter
    sessions: ChatSessionScope
    steps: ActivityStepEmitter
    ids: RunIds = field(default_factory=RunIds)
    scope: ScopeState = field(default_factory=ScopeState)
    config: ConfigState = field(default_factory=ConfigState)
    retrieval: RetrievalState = field(default_factory=RetrievalState)
    generation: GenerationState = field(default_factory=GenerationState)
    verification: VerificationState = field(default_factory=VerificationState)
    persist: PersistState = field(default_factory=PersistState)
    latencies_ms: dict[str, int] = field(default_factory=dict)
    total_started: float = 0.0
    ledger: TokenLedger = field(default_factory=TokenLedger)
    # Absolute ``perf_counter`` deadline of the run; ``None`` means no budget (B2 sets it).
    deadline: float | None = None
    # Stages that were skipped or degraded, recorded by the runner (names and reasons only).
    degradations: list[dict[str, str]] = field(default_factory=list)
    # Tasks started by stages; the runner cancels the unfinished ones when the run ends.
    background_tasks: list[asyncio.Task[Any]] = field(default_factory=list)
    # Set by a stage that produced the final answer (blocked, scope inventory, guidance).
    terminal: bool = False
    # anchor: A1 streaming
    stream: StreamState = field(default_factory=StreamState)
    # anchor: A2 resilience
    # anchor: B1 ledger routing injection
    # Random boundary of the context markers, shared by every prompt of this run (R05-09).
    context_boundary: str = field(default_factory=new_context_boundary)
    # Prompt-injection scan of the reranked chunks (R05-09); ``None`` when no scan ran.
    context_injection: ContextInjectionScanResult | None = None
    # anchor: B2 budget caches
    # R05-04: absolute ``perf_counter`` deadline applied by the optional-stage policies
    # (stages/policies.py); ``None`` when CHAT_TOTAL_DEADLINE_MS is 0. Required stages never
    # see it (the runner's own ``deadline`` hook stays unset).
    budget_deadline: float | None = None
    # Optional stages skipped or degraded (trust metadata ``stage_degradations``).
    stage_degradations: list[StageDegradationRecord] = field(default_factory=list)
    # R05-04/R05-05: the original question's embedding, started by resolve_config while
    # the configuration is resolved and awaited by retrieve.
    prefetched_embedding: asyncio.Task[CachedEmbedding] | None = None
    # R05-05: verified-answer shortcut evaluation (stage 4); ``None`` when it did not run.
    verified_answer_match: VerifiedAnswerMatch | None = None
    # R12-07: adaptive pipeline depth (question complexity and the skip/run decisions).
    depth: DepthState = field(default_factory=DepthState)
    # R12-08: result caches (permission fingerprint, hits, the answer lookup).
    cache: CacheState = field(default_factory=CacheState)
    # R12-09: follow-up question condensing (CHAT_HISTORY_MODE).
    history: HistoryState = field(default_factory=HistoryState)

    @property
    def question(self) -> str:
        """The question retrieval and the answer use: the standalone rewrite of a follow-up
        (R12-09), else the question as asked."""
        standalone = self.history.standalone_question
        return standalone if standalone is not None else self.request.payload.question

    async def emit(self, event: ChatEvent) -> None:
        await self.emitter.emit(event)

    async def emit_step(
        self,
        step_key: str,
        label: str,
        state: str,
        detail: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        await self.steps.emit_step(step_key, label, state, detail, duration_ms)

    @property
    def job_id(self) -> str:
        chat_session_id = self.ids.chat_session_id
        return str(chat_session_id) if chat_session_id is not None else ""
