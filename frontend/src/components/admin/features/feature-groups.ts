import type { FeatureFlagDetail } from "@/lib/api/feature-flags";

/** The features in the order they are shown, by what they change. */
const GROUPS = {
  answers: [
    "query_rewriting",
    "query_rewrite_preview",
    "hybrid_retrieval",
    "dynamic_retrieval_routing",
    "context_packing",
    "language_aware_rag",
    "grounded_answer_verification",
    "conflict_detection",
    "planner_critic_refiner",
    "tree_search_reasoning",
  ],
  assistants: [
    "agents",
    "automations",
    "chat_tool_orchestration",
    "org_memory",
    "mcp",
    "external_mcp_connectors",
  ],
  documents: [
    "connectors",
    "advanced_pdf_extraction",
    "chunking_profiles",
    "adaptive_chunking",
    "pipeline_explorer",
    "graph_extraction",
    "graph_explorer",
    "graph_rag",
  ],
  models: [
    "local_llm_profiles",
    "provider_fallback",
    "experimental_profiles",
    "org_model_credentials",
  ],
  control: [
    "authorization_enforcement",
    "ai_security_monitoring",
    "ai_security_inline_guard",
    "data_scan_policies_v2",
    "evaluations",
    "evaluation_run_engine_v2",
    "evaluation_schedules",
    "organization_full_export",
  ],
} as const;

export type FeatureGroup = keyof typeof GROUPS | "other";

/** The server refuses changes to these from an organization. */
export const OPERATOR_ONLY: ReadonlySet<string> = new Set([
  "org_model_credentials",
]);

export type FeatureFilter = "all" | "on" | "off" | "changed";
export const FEATURE_FILTERS: readonly FeatureFilter[] = [
  "all",
  "on",
  "off",
  "changed",
];

export const passes = (flag: FeatureFlagDetail, filter: FeatureFilter) =>
  filter === "all" ||
  (filter === "changed"
    ? flag.has_org_override
    : flag.enabled === (filter === "on"));

/** Groups with at least one feature; a feature without a group is not lost. */
export function groupFeatures(
  flags: readonly FeatureFlagDetail[],
): { group: FeatureGroup; flags: FeatureFlagDetail[] }[] {
  const rest = new Map(flags.map((flag) => [flag.name, flag]));
  const groups: { group: FeatureGroup; flags: FeatureFlagDetail[] }[] = (
    Object.keys(GROUPS) as (keyof typeof GROUPS)[]
  ).map((group) => ({
    group,
    flags: GROUPS[group].flatMap((name) => {
      const flag = rest.get(name);
      rest.delete(name);
      return flag ? [flag] : [];
    }),
  }));
  groups.push({ group: "other", flags: [...rest.values()] });
  return groups.filter((entry) => entry.flags.length > 0);
}
