"""Versioned answer trust metadata contract (F307).

This module defines stable, security-filtered DTOs for answer trust metadata.
The schema_version field allows frontend consumers to handle contract evolution
without breaking. Raw prompts, chain-of-thought, ACL snapshots, and internal
UUIDs are excluded.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.domains.chat.schemas.pipeline_depth import PipelineDepthRecord
from app.domains.chat.schemas.related_sources import RelatedSourcesRecord
from app.domains.chat.schemas.result_cache import ResultCacheRecord


class CitationTrustRecord(BaseModel):
    """Trust-enriched citation record.

    Omits source_acl_snapshot (internal ACL details) and keeps only
    user-facing provenance and freshness fields.

    F311 additions:
      freshness_state      — normalized display state for the trust panel
      doc_last_updated_at  — when the document was last modified
      doc_review_owner_id  — who is responsible for reviewing this document
      doc_unreviewed_warning — True when the source is pending review
      doc_deprecated_warning — True when the source is deprecated/archived/superseded
    """

    document_id: str
    chunk_id: str
    filename: str | None = None
    page_number: int | None = None
    score: float | None = None
    similarity_score: float | None = None
    rerank_score: float | None = None
    original_rank: int | None = None
    final_rank: int | None = None
    text_snippet: str | None = None
    source_provider: str | None = None
    source_provider_label: str | None = None
    source_title: str | None = None
    source_key: str | None = None
    source_section: str | None = None
    source_deep_link: str | None = None
    source_last_synced_at: datetime | None = None
    source_trust_status: (
        Literal["trusted", "stale", "revoked", "deleted", "unknown", "uploaded"] | None
    ) = None
    conflict_status: Literal["preferred", "conflicting", "neutral"] | None = None
    doc_trust_status: str | None = None
    doc_quality_state: str | None = None
    doc_review_status: str | None = None
    doc_version_label: str | None = None
    doc_review_due_date: date | None = None
    doc_expiry_date: date | None = None
    doc_stale_warning: bool = False
    doc_expired_warning: bool = False
    doc_is_excluded_status: bool = False
    doc_draft_warning: bool = False
    is_table_chunk: bool = False
    table_caption: str | None = None
    table_row_count: int | None = None
    table_col_count: int | None = None
    table_headers: list[str] = Field(default_factory=list)
    doc_ocr_quality_status: str | None = None
    doc_ocr_low_confidence_warning: bool = False
    # F311 — normalized freshness state + provenance display fields
    freshness_state: (
        Literal["current", "stale", "expired", "deprecated", "draft", "unreviewed", "unknown"]
        | None
    ) = None
    doc_last_updated_at: datetime | None = None
    doc_review_owner_id: str | None = None
    doc_unreviewed_warning: bool = False
    doc_deprecated_warning: bool = False
    doc_draft_warning: bool = False
    # F315 — evidence quality: table extraction and document processing signals
    table_extraction_confidence: float | None = None
    table_low_confidence_warning: bool = False
    doc_extraction_quality: str | None = None
    doc_extraction_warning: bool = False
    doc_processing_warning: bool = False


class ConfidenceReasonRecord(BaseModel):
    """Single explainable signal that contributed to the confidence score (F310)."""

    code: str
    label: str
    impact: Literal["positive", "negative", "neutral"]
    magnitude: float = Field(ge=0.0, le=1.0)


class ConfidenceTrustRecord(BaseModel):
    """Confidence score breakdown for the answer."""

    score: float = Field(ge=0.0, le=1.0)
    category: Literal["low", "medium", "high"]
    trust_level: Literal["high", "medium", "low", "warning", "not_found"] = "low"
    citation_support_score: float = Field(ge=0.0, le=1.0)
    citation_validation_score: float = Field(ge=0.0, le=1.0)
    citation_coverage_score: float = Field(ge=0.0, le=1.0)
    retrieval_agreement_score: float = Field(ge=0.0, le=1.0)
    top_similarity: float = Field(ge=0.0, le=1.0)
    average_similarity: float = Field(ge=0.0, le=1.0)
    top_rerank_score: float = Field(ge=0.0, le=1.0)
    raw_score: float = Field(ge=0.0, le=1.0)
    citation_validation_multiplier: float = Field(ge=0.0, le=1.0)
    not_found_penalty_multiplier: float = Field(ge=0.0, le=1.0)
    freshness_multiplier: float = Field(ge=0.0, le=1.0, default=1.0)
    ocr_quality_multiplier: float = Field(ge=0.0, le=1.0, default=1.0)
    conflict_multiplier: float = Field(ge=0.0, le=1.0, default=1.0)
    table_quality_multiplier: float = Field(ge=0.0, le=1.0, default=1.0)
    extraction_quality_multiplier: float = Field(ge=0.0, le=1.0, default=1.0)
    graph_evidence_boost: float = Field(ge=0.0, le=1.0, default=0.0)
    verification_support_score: float | None = None
    not_found_signal: bool
    no_context: bool
    reasons: list[ConfidenceReasonRecord] = Field(default_factory=list)


class RetrievalDiagnosticsRecord(BaseModel):
    """Safe subset of pipeline retrieval diagnostics."""

    retrieval_candidate_count: int = 0
    # Different files among those chunks; null for answers from before it was recorded.
    retrieved_document_count: int | None = None
    retrieval_count: int = 0
    selected_count: int = 0
    top_k: int = 0
    search_mode: str | None = None
    source_scope_mode: str | None = None
    source_scope_label: str | None = None
    retrieval_profile_name: str | None = None
    retrieval_profile_scope: str | None = None
    retrieval_profile_source: str | None = None
    retrieval_filters: list[str] = Field(default_factory=list)
    rerank_applied: bool = False
    rerank_provider: str | None = None
    rerank_model: str | None = None
    rerank_score_min: float | None = None
    rerank_score_max: float | None = None
    rerank_fallback_used: bool = False
    rerank_fallback_reason: str | None = None
    request_id: str | None = None
    trace_request_id: str | None = None
    parallel_branch_count: int = 0
    parallel_branch_failure_count: int = 0
    parallel_branch_timeout_count: int = 0
    parallel_branches: list[RetrievalBranchRecord] = Field(default_factory=list)
    hybrid_retrieval_enabled: bool = False
    hybrid_vector_hit_count: int = 0
    hybrid_keyword_hit_count: int = 0
    query_rewriting_applied: bool = False
    query_decomposed: bool = False
    sub_query_count: int = 0
    parent_context_expanded_count: int = 0
    graph_context_used: bool = False
    graph_context_unavailable: bool = False
    graph_chunk_count: int = 0
    freshness_excluded_count: int = 0
    freshness_boosted_count: int = 0


class QueryInterpretationRecord(BaseModel):
    """Safe query interpretation surfaced in the trust panel."""

    answer_mode: Literal["grounded", "guidance"] = "grounded"
    intent: Literal[
        "lookup",
        "summary",
        "comparison",
        "policy",
        "troubleshooting",
        "compliance",
        "connector_search",
        "graph_entity_search",
        "product_guidance",
    ]
    intent_label: str
    complexity: Literal["simple", "complex", "multi_part"]
    retrieval_strategy: Literal["original", "rewrite", "decompose"]
    rewrite_preview_enabled: bool = True
    rewritten_query_preview: str | None = None
    sub_queries: list[str] = Field(default_factory=list)
    guidance_topic: (
        Literal[
            "onboarding",
            "ui_help",
            "empty_state",
            "source_scope",
            "how_to_use",
        ]
        | None
    ) = None


class GroundedVerificationRecord(BaseModel):
    """Results of the post-generation grounded answer verifier (F296/F338)."""

    applied: bool = False
    verdict: str | None = None
    score: float | None = None
    aggregate_support_score: float = Field(ge=0.0, le=1.0, default=0.0)
    claim_count: int = 0
    supported_count: int = 0
    partially_supported_count: int = 0
    unsupported_count: int = 0
    unverifiable_count: int = 0
    conflicting_count: int = 0
    not_enough_evidence_count: int = 0
    removed_count: int = 0
    reason_codes: list[str] = Field(default_factory=list)
    claims: list[ClaimSupportRecord] = Field(default_factory=list)
    mode: str | None = None
    threshold: float | None = None


class ClaimSupportRecord(BaseModel):
    """Claim-level support details with citation mapping."""

    claim_index: int = Field(ge=1)
    claim_text: str
    support_status: Literal[
        "supported",
        "partially_supported",
        "unsupported",
        "unverifiable",
        "conflicting",
        "not_enough_evidence",
    ]
    support_score: float = Field(ge=0.0, le=1.0)
    evidence_match_score: float = Field(ge=0.0, le=1.0)
    source_quality_score: float = Field(ge=0.0, le=1.0)
    rerank_score: float = Field(ge=0.0, le=1.0)
    chunk_coverage_score: float = Field(ge=0.0, le=1.0)
    citation_indices: list[int] = Field(default_factory=list)


class ModelMetadataRecord(BaseModel):
    """LLM and prompt template metadata.

    Excludes the internal prompt_template_version_id UUID.
    """

    llm_model: str | None = None
    llm_provider: str | None = None
    embedding_model: str | None = None
    fallback_used: bool = False
    fallback_from: str | None = None
    fallback_to: str | None = None
    fallback_reason: str | None = None
    prompt_template_key: str | None = None
    prompt_template_version: int | None = None
    # R12-05: the answer prompt format sent (``lean`` or ``legacy``) and its built-in
    # version; ``None`` when no answer prompt was built (not-found before generation).
    prompt_format: Literal["lean", "legacy"] | None = None
    prompt_format_version: int | None = None


# Stable codes; the English texts next to them stay for older clients.
FreshnessWarningCode = Literal[
    "all_excluded_fallback",
    "stale_sources",
    "unreviewed_sources",
    "draft_sources",
    "deprecated_sources",
    "excluded_sources",
]
EvidenceWarningCode = Literal[
    "table_low_confidence", "extraction_quality_low", "processing_incomplete"
]
ConflictSummaryCode = Literal["sources_disagree", "sources_partly_disagree"]


class FreshnessWarningItem(BaseModel):
    code: FreshnessWarningCode
    count: int = 0


class EvidenceWarningItem(BaseModel):
    code: EvidenceWarningCode
    count: int = 0


def conflict_summary_code(detected: bool, agreement_level: str) -> ConflictSummaryCode | None:
    if not detected:
        return None
    return "sources_partly_disagree" if agreement_level == "partial" else "sources_disagree"


class ConflictStatusRecord(BaseModel):
    """Source conflict detection results."""

    detected: bool = False
    agreement_level: Literal["full", "partial", "conflicting"] = "full"
    conflict_count: int = 0
    conflicting_document_ids: list[str] = Field(default_factory=list)
    preferred_document_ids: list[str] = Field(default_factory=list)
    conflict_summary: str | None = None
    conflict_summary_code: ConflictSummaryCode | None = None


class PolicyEnforcementRecord(BaseModel):
    """AI response policy outcomes (F268)."""

    applied: bool = False
    outcome: str | None = None
    violated_rules: list[str] = Field(default_factory=list)
    warning_flags: list[str] = Field(default_factory=list)
    has_disclaimer: bool = False


class SourceFreshnessRecord(BaseModel):
    """Source freshness warning summary (F297/F311)."""

    warning: bool = False
    warning_reason: str | None = None
    warning_reasons: list[str] = Field(default_factory=list)
    warning_items: list[FreshnessWarningItem] = Field(default_factory=list)
    stale_count: int = 0
    excluded_count: int = 0
    boosted_count: int = 0
    unreviewed_count: int = 0
    deprecated_count: int = 0
    draft_count: int = 0
    all_excluded_fallback: bool = False


class EvidenceQualityRecord(BaseModel):
    """Aggregated evidence quality signals across all cited sources (F315).

    Captures table extraction confidence, document extraction health, and
    processing completeness issues that may reduce answer reliability.
    """

    table_low_confidence_count: int = 0
    extraction_warning_count: int = 0
    processing_warning_count: int = 0
    any_incomplete_documents: bool = False
    warning_reasons: list[str] = Field(default_factory=list)
    warning_items: list[EvidenceWarningItem] = Field(default_factory=list)


class CriticWarningRecord(BaseModel):
    """A single quality warning produced by the answer critic (F339)."""

    code: str
    detail: str
    severity: Literal["low", "medium", "high"]


class PlannerCriticRecord(BaseModel):
    """Planner strategy classification, critic warnings, and refiner outcome (F339).

    Populated when feature_enable_planner_critic_refiner is active and the
    question strategy (or mode=always) triggers the critic+refiner pass.
    """

    strategy: str = "standard"
    high_risk: bool = False
    critic_warnings: list[CriticWarningRecord] = Field(default_factory=list)
    critic_severity: Literal["none", "low", "medium", "high"] = "none"
    refiner_applied: bool = False
    draft_changed: bool = False
    unsupported_claims_removed: int = 0
    planner_latency_ms: int = 0
    critic_latency_ms: int = 0
    refiner_latency_ms: int = 0


class RetrievalMethodRecord(BaseModel):
    """Dynamically selected retrieval method for this query (F341).

    Populated when feature_enable_dynamic_retrieval_routing is active.
    Shows which retrieval approach Rudix chose and whether an override was applied.
    The internal `reason` field is excluded — only the public label is returned.
    """

    method: str = "vector"
    method_label: str = "Vector search"
    override_applied: bool = False
    override_source: Literal["user", "rag_profile", None] = None
    routing_latency_ms: int = 0


class RetrievalBranchRecord(BaseModel):
    """Per-branch diagnostics for parallel retrieval fan-out."""

    branch_name: str
    latency_ms: int = 0
    succeeded: bool = False
    retries: int = 0
    candidate_count: int = 0
    error_code: str | None = None
    skipped: bool = False


class ChatToolCallRecord(BaseModel):
    """Authorization and execution outcome for one tool capability (F342)."""

    tool_name: str
    tool_purpose: str
    authorized: bool
    executed: bool
    succeeded: bool
    fallback_used: bool
    latency_ms: int = 0
    denial_reason: str | None = None
    error_code: str | None = None


class ToolOrchestrationRecord(BaseModel):
    """Aggregated result of the permission-aware adaptive tool orchestration step (F342).

    Populated when feature_enable_chat_tool_orchestration is active.
    Shows which tools were selected, authorized, executed, and whether fallbacks fired.
    Tool call details include per-tool authorization outcomes for the trust panel.
    """

    enabled: bool = False
    tool_count: int = 0
    authorized_count: int = 0
    executed_count: int = 0
    succeeded_count: int = 0
    fallback_count: int = 0
    denied_count: int = 0
    orchestration_latency_ms: int = 0
    tool_calls: list[ChatToolCallRecord] = Field(default_factory=list)


class ContextInjectionRecord(BaseModel):
    """Prompt-injection scan of the retrieved chunks (R05-09).

    Lists the ids of chunks whose text matched an injection pattern and the action taken
    (flag, downrank, or drop). Never carries chunk text. ``scanned`` is false when no
    chunks reached the scan (refusals, guidance answers, empty retrieval).
    """

    scanned: bool = False
    action: Literal["flag", "downrank", "drop"] | None = None
    flagged_count: int = 0
    flagged_chunk_ids: list[str] = Field(default_factory=list)


class StageDegradationRecord(BaseModel):
    """An optional pipeline stage that was skipped or degraded (R05-04).

    ``reason`` is ``deadline`` (the run's total deadline ran out), ``budget`` (the stage's
    own budget ran out) or ``error``. ``action`` names what the run did instead, for
    example ``original_question``, ``vector_only``, ``original_order``, ``skipped``,
    ``single_generation`` or ``answer_withheld``. Never carries request or document text.
    """

    stage: str
    reason: Literal["deadline", "budget", "error"]
    action: str


class StageSkipRecord(BaseModel):
    """An optional stage the stage gate did not run (0.9.0, R09-09).

    ``reason`` is ``plan_excluded`` (the organisation's plan excludes the stage; wins over
    flags, profiles, and policies), ``flag_off`` (the organisation-resolved feature flag is
    off), or ``profile_off`` (the RAG profile turns it off). It records the gate decision,
    not whether the stage would have applied to this question. Names and reasons only.
    """

    stage: str
    reason: Literal["plan_excluded", "flag_off", "profile_off"]


class AnswerTrustMetadataResponse(BaseModel):
    """Versioned, organization-scoped answer trust metadata contract.

    schema_version is bumped when a breaking field change is introduced,
    allowing frontend consumers to branch on contract evolution without
    deployment coupling.
    """

    schema_version: Literal["1"] = "1"
    organization_id: str
    message_id: str
    not_found: bool
    citation_validation_failed: bool
    verification_failed: bool
    confidence: ConfidenceTrustRecord
    citations: list[CitationTrustRecord]
    retrieval: RetrievalDiagnosticsRecord
    query_interpretation: QueryInterpretationRecord | None = None
    grounded_verification: GroundedVerificationRecord
    model: ModelMetadataRecord
    conflict: ConflictStatusRecord
    policy: PolicyEnforcementRecord
    freshness: SourceFreshnessRecord
    evidence_quality: EvidenceQualityRecord
    planner_critic: PlannerCriticRecord = Field(default_factory=PlannerCriticRecord)
    retrieval_method: RetrievalMethodRecord = Field(default_factory=RetrievalMethodRecord)
    tool_orchestration: ToolOrchestrationRecord = Field(default_factory=ToolOrchestrationRecord)
    context_injection: ContextInjectionRecord = Field(default_factory=ContextInjectionRecord)
    # Optional stages skipped or degraded by the latency budget (R05-04); empty otherwise.
    stage_degradations: list[StageDegradationRecord] = Field(default_factory=list)
    # Optional stages the stage gate skipped, with the reason (R09-09); additive.
    stage_skips: list[StageSkipRecord] = Field(default_factory=list)
    # R12-07: adaptive depth decisions; ``None`` when every adaptive setting is off.
    pipeline_depth: PipelineDepthRecord | None = None
    # R12-08: which result caches served this answer; ``None`` when none did.
    result_cache: ResultCacheRecord | None = None
    # R14-09: related sources added to the context; ``None`` when the expansion did not run.
    related_sources: RelatedSourcesRecord | None = None
    generated_at: datetime


GroundedVerificationRecord.model_rebuild()
ConfidenceTrustRecord.model_rebuild()
QueryInterpretationRecord.model_rebuild()
EvidenceQualityRecord.model_rebuild()
PlannerCriticRecord.model_rebuild()
RetrievalMethodRecord.model_rebuild()
ChatToolCallRecord.model_rebuild()
ToolOrchestrationRecord.model_rebuild()
AnswerTrustMetadataResponse.model_rebuild()
