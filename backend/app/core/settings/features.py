"""Feature flags and agent runtime settings."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Literal

from pydantic import (
    BaseModel,
    Field,
)

from app.core.settings.enums import (
    Environment,
)

if TYPE_CHECKING:
    from app.core.config import Settings


class FeaturesSettings(BaseModel):
    agent_max_steps: int = Field(default=12, ge=1, le=200)
    agent_max_parallel_tool_calls: int = Field(default=4, ge=1, le=50)
    agent_tool_max_calls_per_run: int = Field(default=30, ge=1, le=500)
    agent_tool_timeout_ms: int = Field(default=8000, ge=100, le=300000)
    # Tools that call a chat model (``MODEL_TOOL_NAMES``); never below AGENT_TOOL_TIMEOUT_MS.
    agent_model_tool_timeout_ms: int = Field(default=60_000, ge=100, le=300_000)
    agent_tool_max_input_bytes: int = Field(default=32768, ge=512, le=10000000)
    agent_tool_max_output_bytes: int = Field(default=65536, ge=512, le=10000000)
    agent_tool_max_retry_attempts: int = Field(default=1, ge=0, le=10)
    agent_prompt_injection_guard_enabled: bool = True
    agent_document_instruction_guard_enabled: bool = True
    # R13-01: ``plan`` runs the fixed keyword plan (default and fallback); ``tool_loop`` lets
    # the organization's ``agentic`` model choose tools through native tool calling. Providers
    # without native tools always run ``plan``.
    agent_runtime_mode: Literal["plan", "tool_loop"] = "plan"
    # R13-01: default run budgets of ``tool_loop`` runs (a request may lower them); ``plan``
    # runs keep no token or cost cap unless the request sets one.
    agent_run_max_total_tokens: int = Field(default=200_000, ge=1, le=10_000_000)
    agent_run_max_cost_usd: Decimal = Field(
        default=Decimal("1.00"), ge=Decimal("0"), le=Decimal("1000000")
    )
    # R13-02: token budget of one tool's serialized specification (name, model description,
    # input schema) in the ``tool_loop`` static prefix; a tool over it is not offered.
    agent_tool_spec_max_tokens: int = Field(default=250, ge=50, le=4000)
    # R13-02: estimated tokens of chunk text one ``read_chunks`` call returns.
    agent_read_chunks_max_tokens: int = Field(default=2000, ge=100, le=20000)
    # R13-03: newest tool results a ``tool_loop`` run keeps in full; older ones are replaced
    # by a compact summary that keeps their identifiers.
    agent_history_keep_recent_results: int = Field(default=4, ge=1, le=50)
    # R13-04: most retrieved chunks a ``tool_loop`` final answer is generated from.
    agent_final_answer_max_chunks: int = Field(default=12, ge=1, le=50)
    # Agent tasks with a ``workflow_type``: most documents one task reads (the best matches
    # when more were chosen), and passages it gives the model in total.
    agent_workflow_max_documents: int = Field(default=10, ge=2, le=50)
    agent_workflow_max_passages: int = Field(default=24, ge=4, le=100)
    # R13-05: identical tool calls a ``tool_loop`` run may repeat (answered from the run's
    # own results) before the run ends with ``budget_reached`` ``repeated_calls``.
    agent_tool_loop_max_repeated_calls: int = Field(default=3, ge=1, le=50)
    # R13-06: cross-run cache of read-only tool results (``search_documents``,
    # ``get_document_outline``): on/off and the entry lifetime (short; keyed by the
    # principal's permission fingerprint and the index generation).
    agent_tool_cache_enabled: bool = True
    agent_tool_cache_ttl_seconds: int = Field(default=60, ge=1, le=3600)
    # F220: Model profiles and provider policy
    # feature_enable_local_llm_profiles — show local provider in admin model profile UI/API.
    # feature_enable_local_embedding_profiles — same for embedding task profiles.
    # feature_enable_provider_fallback — allow routing to a cloud fallback on local failure.
    #   WARNING: when True, private document context may be sent to the cloud provider on
    #   fallback. Requires explicit governance acknowledgment before enabling in production.
    #   See docs/19_LOCAL_LLM_PROVIDER_INTEGRATION.md — Security and Privacy section.
    feature_enable_local_llm_profiles: bool = False
    feature_enable_local_embedding_profiles: bool = False
    feature_enable_provider_fallback: bool = False
    feature_allow_request_model_override: bool = False
    feature_enable_experimental_profiles: bool = False
    feature_enable_pipeline_explorer: bool = True
    feature_enable_agents: bool | None = None
    # Authorization enforcement mode (F336).
    # True (default): policy denies block access and return 403/404.
    # False: soft/canary mode — denials are logged but access is allowed.
    # Disable only during staged rollout on existing deployments; re-enable before GA.
    feature_enable_authorization_enforcement: bool = True
    feature_expose_config_snapshot: bool = True
    # WebSocket chat transport (F277).
    feature_chat_websocket_enabled: bool = True
    ws_chat_max_connections_per_user: int = Field(default=3, ge=1, le=20)
    ws_chat_idle_timeout_seconds: int = Field(default=300, ge=30, le=3600)
    ws_chat_heartbeat_interval_seconds: int = Field(default=30, ge=10, le=120)
    # R05-03: "live" streams answer tokens as the model writes them (provisional until
    # generation.final); "buffered" sends the verified text only. Strict grounded
    # verification, blocking AI-policy rules, and tree search always buffer.
    chat_stream_mode: Literal["live", "buffered"] = "live"
    # WebSocket chat auth (R02-10): single-use handshake tickets from POST /chat/ws-ticket.
    # The legacy ?token= handshake and CHAT_WS_ALLOW_QUERY_TOKEN were removed in 1.0.0
    # (app/core/settings/removed.py warns when the variable is still set).
    chat_ws_ticket_ttl_seconds: int = Field(default=30, ge=5, le=300)
    # R05-13: resumable chat runs. Every WebSocket run event is buffered in Redis for
    # chat_resume_buffer_ttl_seconds (at most chat_resume_buffer_max_events entries; beyond
    # that consecutive deltas are coalesced). A dropped socket keeps its run alive for
    # chat_ws_resume_grace_seconds (0 cancels on drop, as before 0.5.0) so chat.resume on
    # a new connection can replay and follow it; chat_resume_poll_ms is the tail interval.
    chat_ws_resume_grace_seconds: int = Field(default=30, ge=0, le=600)
    chat_resume_buffer_ttl_seconds: int = Field(default=300, ge=10, le=3600)
    chat_resume_buffer_max_events: int = Field(default=2000, ge=10, le=100000)
    chat_resume_poll_ms: int = Field(default=200, ge=10, le=5000)
    # R05-01/R05-02: CHAT_PIPELINE_V2 (deprecated 0.5.0) was removed in 1.0.0; POST /chat and
    # the chat WebSocket always run the staged pipeline.
    # Table-aware retrieval (F298): boost table chunks when the query looks tabular.
    # feature_enable_table_aware_retrieval gates the entire feature.
    # table_retrieval_boost_multiplier: score multiplier applied to table chunks on table-like queries.
    # 0.9.0 (R09-08): deprecated, on by default since 0.1.0 with no per-organisation use;
    # kept in 1.0.0 (not one release old), removal 1.1.0 (docs/29).
    feature_enable_table_aware_retrieval: bool = True
    table_retrieval_boost_multiplier: float = Field(default=1.25, ge=1.0, le=5.0)
    # OCR quality downranking (F299): penalise retrieval scores for low-confidence OCR chunks.
    # 0.9.0 (R09-08): deprecated, on by default since 0.1.0 with no per-organisation use;
    # kept in 1.0.0 (not one release old), removal 1.1.0 (docs/29).
    feature_enable_ocr_quality_downranking: bool = True
    # Parent-context expansion (F300): replace child-chunk text with parent section text in the
    # LLM prompt while keeping citations on the precise child chunk.
    # parent_context_max_tokens_per_chunk: estimated-token cap per expanded parent text.
    # 0.9.0 (R09-08): deprecated, on by default since 0.1.0 with no per-organisation use;
    # kept in 1.0.0 (not one release old), removal 1.1.0 (docs/29).
    feature_enable_parent_context_expansion: bool = True
    parent_context_max_tokens_per_chunk: int = Field(default=512, ge=64, le=8192)
    # Strict context packing (F340): priority scoring, rejection rules, and global token budget
    # applied after reranking.  Disabled by default; enable per RAG profile via
    # context_packing_enabled.  This system flag gates the feature entirely.
    feature_enable_context_packing: bool = False
    # Dynamic retrieval strategy routing (F341).
    # When True, the RetrievalStrategyRouter auto-selects a retrieval method
    # (vector / keyword / hybrid / table_aware / parent_child / graph_rag /
    # connector_aware) based on the question's planner strategy.
    feature_enable_dynamic_retrieval_routing: bool = False
    # When True, API callers may pass retrieval_strategy_override in the request
    # body to force a specific retrieval method for that query.
    feature_enable_retrieval_strategy_user_override: bool = False
    # Permission-aware adaptive tool orchestration (F342): selects and authorizes
    # chat-pipeline tools based on planner strategy, feature flags, principal roles,
    # and org-level policy overrides. Tool call decisions are logged and surfaced in
    # the trust panel. Default off — enable after baseline pipeline is validated.
    feature_enable_chat_tool_orchestration: bool = False
    # Tree-search reasoning (F346): fan out multiple candidate answers for high-risk,
    # multi-source questions and select the safest supported answer. Disabled by
    # default so simple questions keep the single-pass path.
    feature_enable_tree_search_reasoning: bool = False
    tree_search_max_candidates: int = Field(default=3, ge=1, le=10)
    tree_search_timeout_seconds: float = Field(default=6.0, ge=0.5, le=60.0)
    tree_search_max_total_tokens: int = Field(default=6000, ge=256, le=100_000)
    tree_search_max_total_cost_usd: float = Field(default=0.03, ge=0.0, le=1000.0)
    tree_search_min_selected_score: float = Field(default=0.45, ge=0.0, le=1.0)
    tree_search_min_context_chunks: int = Field(default=2, ge=1, le=10)
    # Org workflow memory and user preferences (F343). Off by default; enable once
    # permission-scoping and redaction are validated for the target org.
    feature_enable_org_memory: bool = False
    # PDF extraction pipeline (F237).
    feature_enable_advanced_pdf_extraction: bool = True
    pdf_extraction_enable_tables: bool = True
    # Tables without ruling lines and complete names for columns under a merged header. The
    # docproc PDF engine has neither: turn this off for a parity (shadow) run.
    pdf_extraction_aligned_tables: bool = True
    pdf_extraction_enable_images: bool = True
    pdf_extraction_max_pages: int = Field(default=500, ge=1, le=5000)
    pdf_extraction_scanned_coverage_threshold: float = Field(default=0.05, ge=0.0, le=1.0)
    pdf_extraction_mixed_coverage_threshold: float = Field(default=0.50, ge=0.0, le=1.0)
    answer_language_workspace_default: str = Field(
        default="en",
        pattern=r"^(en|de|es|fr)$",
    )


def validate_agents_default(settings: Settings) -> None:
    if settings.feature_enable_agents is None:
        settings.feature_enable_agents = settings.environment in {
            Environment.development,
            Environment.test,
        }
