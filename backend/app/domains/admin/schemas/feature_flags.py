from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

# Canonical flag names. These map to settings.feature_enable_<name>.
FeatureFlagName = Literal[
    "agents",
    "authorization_enforcement",
    "mcp",
    "connectors",
    "evaluations",
    "chunking_profiles",
    "adaptive_chunking",
    "graph_rag",
    "graph_extraction",
    "graph_explorer",
    "advanced_pdf_extraction",
    "language_aware_rag",
    "pipeline_explorer",
    "local_llm_profiles",
    "experimental_profiles",
    "provider_fallback",
    "external_mcp_connectors",
    "query_rewriting",
    "query_rewrite_preview",
    "tree_search_reasoning",
    "org_memory",
    # 0.9.0 (R09-08): organisation overrides for the section 4.5 retrieval and trust flags.
    "hybrid_retrieval",
    "context_packing",
    "dynamic_retrieval_routing",
    "grounded_answer_verification",
    "conflict_detection",
    "planner_critic_refiner",
    "chat_tool_orchestration",
    # 1.1.0 (R11-07): organization-owned model keys in provider resolution.
    "org_model_credentials",
    # 1.7.0 (R17-09): full organization export (kind "full") on the portability API.
    "organization_full_export",
    # 1.8.0 (R18-02): batched, resumable evaluation run engine.
    "evaluation_run_engine_v2",
    "evaluation_schedules",
    # 1.9.0 (R19-02 to R19-04): AI Protect activity events, detection, and issues.
    "ai_security_monitoring",
    # 1.9.0 (R19-05, R19-06): content detectors, restricted topics, data scan policies.
    "data_scan_policies_v2",
    # 1.9.0 (R19-07): checks before content leaves Rudix.
    "ai_security_inline_guard",
    # Automations (AU-02): recipes that run for a person by time or by change.
    "automations",
]

ALL_FLAG_NAMES: tuple[FeatureFlagName, ...] = (
    "agents",
    "authorization_enforcement",
    "mcp",
    "connectors",
    "evaluations",
    "chunking_profiles",
    "adaptive_chunking",
    "graph_rag",
    "graph_extraction",
    "graph_explorer",
    "advanced_pdf_extraction",
    "language_aware_rag",
    "pipeline_explorer",
    "local_llm_profiles",
    "experimental_profiles",
    "provider_fallback",
    "external_mcp_connectors",
    "query_rewriting",
    "query_rewrite_preview",
    "tree_search_reasoning",
    "org_memory",
    "hybrid_retrieval",
    "context_packing",
    "dynamic_retrieval_routing",
    "grounded_answer_verification",
    "conflict_detection",
    "planner_critic_refiner",
    "chat_tool_orchestration",
    "org_model_credentials",
    "organization_full_export",
    "evaluation_run_engine_v2",
    "evaluation_schedules",
    "ai_security_monitoring",
    "data_scan_policies_v2",
    "ai_security_inline_guard",
    "automations",
)


class FeatureFlagDetail(BaseModel):
    name: str
    enabled: bool
    env_default: bool
    has_org_override: bool
    override_enabled: bool | None = None
    override_reason: str | None = None
    overridden_by_user_id: str | None = None
    overridden_at: datetime | None = None


class FeatureFlagsResponse(BaseModel):
    organization_id: str
    flags: list[FeatureFlagDetail]


class FeatureFlagSetRequest(BaseModel):
    enabled: bool
    reason: str | None = Field(default=None, max_length=500)


class FeatureFlagSetResponse(BaseModel):
    organization_id: str
    flag: FeatureFlagDetail


class FeatureFlagDeleteResponse(BaseModel):
    organization_id: str
    flag_name: str
    reverted_to_env_default: bool
    env_default: bool


class PublicFeatureFlagsResponse(BaseModel):
    """Safe subset of flag states returned to authenticated non-admin users."""

    flags: dict[str, bool]
