"""Fields of one chat/RAG trace (F271; moved out of ``langfuse_tracer`` in 1.1.0)."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class ChatTraceMetadata:
    """All observable fields from a completed chat/RAG request.

    Pass this to `trace_chat_query()` after the pipeline has finished and
    all data has been persisted. Nothing here should contain raw secrets.
    """

    organization_id: str
    user_id: str
    session_id: str
    message_id: str
    question: str
    answer: str
    scope_mode: str
    # Optional fields — default to safe empty values
    request_id: str | None = None
    source_scope_label: str | None = None
    feature_area: str = "chat"
    # Retrieval
    retrieved_count: int = 0
    selected_count: int = 0
    rerank_applied: bool = False
    rerank_enabled: bool = False
    rerank_provider: str | None = None
    rerank_model: str | None = None
    rerank_fallback_used: bool = False
    rerank_fallback_reason: str | None = None
    rerank_input_count: int = 0
    rerank_batch_count: int = 0
    rerank_prompt_tokens: int = 0
    rerank_completion_tokens: int = 0
    rerank_total_tokens: int = 0
    rerank_cost_usd: Decimal | None = None
    # Answer quality
    cited_count: int = 0
    not_found: bool = False
    citation_validation_failed: bool = False
    conflict_detection_enabled: bool = False
    conflict_detection_applied: bool = False
    conflict_detection_agreement_level: str | None = None
    conflict_detection_conflict_count: int = 0
    conflict_detection_latency_ms: int = 0
    confidence_score: float | None = None
    confidence_category: str | None = None
    # Models and provider routing
    llm_model: str | None = None
    llm_provider: str | None = None
    embedding_model: str | None = None
    fallback_used: bool = False
    fallback_reason: str | None = None
    # Tokens / cost
    embedding_prompt_tokens: int = 0
    llm_prompt_tokens: int = 0
    llm_completion_tokens: int = 0
    llm_total_tokens: int = 0
    estimated_cost_usd: Decimal | None = None
    # Latencies
    latencies_ms: dict[str, int] = field(default_factory=dict)
    answer_latency_ms: int = 0
    # Language
    detected_language: str | None = None
    answer_language_used: str | None = None
    # Prompt template
    prompt_template_key: str | None = None
    prompt_template_version: int | None = None
    # Trust metadata (F317) — safe aggregates only, no raw content
    trust_level: str | None = None
    trust_citation_support_score: float | None = None
    trust_unsupported_claims_removed: int = 0
    trust_stale_source_warning: bool = False
    trust_conflict_detected: bool = False
    trust_ocr_warning: bool = False
    trust_extraction_warning: bool = False
    trust_evidence_quality_warning: bool = False
