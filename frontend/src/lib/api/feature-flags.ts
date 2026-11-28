import type { Served } from "@/lib/api/schema-helpers";
import type { components } from "@/lib/api/generated/schema";

import { apiRequest } from "@/lib/api/request";

type Schemas = components["schemas"];

export type FeatureFlagName =
  | "agents"
  | "mcp"
  | "connectors"
  | "evaluations"
  | "chunking_profiles"
  | "adaptive_chunking"
  | "graph_rag"
  | "graph_extraction"
  | "graph_explorer"
  | "advanced_pdf_extraction"
  | "language_aware_rag"
  | "pipeline_explorer"
  | "local_llm_profiles"
  | "experimental_profiles"
  | "provider_fallback"
  | "external_mcp_connectors"
  | "query_rewrite_preview"
  | "org_memory"
  | "authorization_enforcement"
  | "query_rewriting"
  | "tree_search_reasoning"
  | "hybrid_retrieval"
  | "context_packing"
  | "dynamic_retrieval_routing"
  | "grounded_answer_verification"
  | "conflict_detection"
  | "planner_critic_refiner"
  | "chat_tool_orchestration";

export const ALL_FLAG_NAMES: FeatureFlagName[] = [
  "agents",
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
  "query_rewrite_preview",
  "org_memory",
  "authorization_enforcement",
  "query_rewriting",
  "tree_search_reasoning",
  "hybrid_retrieval",
  "context_packing",
  "dynamic_retrieval_routing",
  "grounded_answer_verification",
  "conflict_detection",
  "planner_critic_refiner",
  "chat_tool_orchestration",
];

export const FLAG_LABELS: Record<FeatureFlagName, string> = {
  agents: "Agentic mode",
  mcp: "MCP integration",
  connectors: "Connectors",
  evaluations: "Evaluations",
  chunking_profiles: "Chunking profiles",
  adaptive_chunking: "Adaptive chunking",
  graph_rag: "GraphRAG retrieval",
  graph_extraction: "Graph extraction",
  graph_explorer: "Graph explorer",
  advanced_pdf_extraction: "Advanced PDF extraction",
  language_aware_rag: "Language-aware RAG",
  pipeline_explorer: "Pipeline explorer",
  local_llm_profiles: "Local LLM profiles",
  experimental_profiles: "Experimental model profiles",
  provider_fallback: "Provider fallback",
  external_mcp_connectors: "External MCP connectors",
  query_rewrite_preview: "Query rewrite preview",
  org_memory: "Organization memory",
  authorization_enforcement: "Authorization enforcement",
  query_rewriting: "Query rewriting",
  tree_search_reasoning: "Tree-search reasoning",
  hybrid_retrieval: "Hybrid retrieval",
  context_packing: "Context packing",
  dynamic_retrieval_routing: "Dynamic retrieval routing",
  grounded_answer_verification: "Grounded answer verification",
  conflict_detection: "Source conflict detection",
  planner_critic_refiner: "Planner, critic and refiner",
  chat_tool_orchestration: "Chat tool orchestration",
};

/** Flags shown with an "experimental" tag (0.9.0 decision table, docs/03). */
export const EXPERIMENTAL_FLAGS: ReadonlySet<string> = new Set([
  "chat_tool_orchestration",
]);

export type FeatureFlagDetail = Served<Schemas["FeatureFlagDetail"]>;

export type FeatureFlagsResponse = Served<Schemas["FeatureFlagsResponse"]>;

export type FeatureFlagSetRequest = Schemas["FeatureFlagSetRequest"];

export type FeatureFlagSetResponse = Served<Schemas["FeatureFlagSetResponse"]>;

export type FeatureFlagDeleteResponse = Served<
  Schemas["FeatureFlagDeleteResponse"]
>;

export type PublicFeatureFlagsResponse = Served<
  Schemas["PublicFeatureFlagsResponse"]
>;

export async function listAdminFeatureFlags(): Promise<FeatureFlagsResponse> {
  return apiRequest<FeatureFlagsResponse>("/admin/feature-flags", {
    method: "GET",
  });
}

export async function setAdminFeatureFlag(
  flagName: string,
  payload: FeatureFlagSetRequest,
): Promise<FeatureFlagSetResponse> {
  return apiRequest<FeatureFlagSetResponse>(
    `/admin/feature-flags/${encodeURIComponent(flagName)}`,
    {
      method: "PUT",
      body: JSON.stringify(payload),
    },
  );
}

export async function clearAdminFeatureFlag(
  flagName: string,
): Promise<FeatureFlagDeleteResponse> {
  return apiRequest<FeatureFlagDeleteResponse>(
    `/admin/feature-flags/${encodeURIComponent(flagName)}`,
    {
      method: "DELETE",
    },
  );
}

export async function getPublicFeatureFlags(): Promise<PublicFeatureFlagsResponse> {
  return apiRequest<PublicFeatureFlagsResponse>("/feature-flags", {
    method: "GET",
  });
}
