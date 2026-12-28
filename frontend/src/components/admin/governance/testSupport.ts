import type { GovernancePolicyResponse } from "@/lib/api/admin-governance";

type Policy = GovernancePolicyResponse["policy"];

/** Governance answer of the server for tests. */
export function governance(
  policy: Partial<Policy> = {},
  rest: Record<string, unknown> = {},
): GovernancePolicyResponse {
  return {
    organization_id: "o1",
    policy: {
      agentic_mode_enabled: true,
      mcp_exposure_enabled: false,
      allow_side_effect_tools: false,
      allowed_tool_names: ["documents.search"],
      budgets: {
        max_steps: 8,
        max_tool_calls_per_run: 12,
        max_tool_timeout_ms: 5000,
        max_tool_input_bytes: 4096,
        max_tool_output_bytes: 8192,
        max_tool_retry_attempts: 1,
        max_total_tokens: null,
        max_total_cost_usd: "2.50",
      },
      external_mcp_servers: [],
      provider_security: {
        local_only_mode: false,
        cloud_fallback_allowed: true,
        allowed_provider_profiles: ["openai"],
        admin_only_model_selection: true,
        retention_warning_acknowledged: false,
      },
      audit_log_retention_days: null,
      ...policy,
    },
    mcp_status: {
      feature_enable_mcp: true,
      mcp_transport: "streamable_http",
      mcp_http_path: "/mcp",
      mcp_http_host: "0.0.0.0",
      mcp_http_port: 8010,
      mcp_auth_required: true,
      mcp_rate_limit_enabled: true,
      feature_enable_external_mcp_connectors: true,
      configured_global_external_servers: 0,
    },
    tool_catalog: [
      {
        name: "documents.search",
        capability: "documents.read",
        effect_policy: "read_only",
        surfaces: ["api"],
        required_roles: ["owner"],
        approval_required: false,
      },
      {
        name: "documents.delete",
        capability: "documents.write",
        effect_policy: "side_effect",
        surfaces: ["api"],
        required_roles: ["owner"],
        approval_required: true,
      },
    ],
    warnings: [],
    policy_updated_at: null,
    policy_updated_by_user_id: null,
    platform_audit_log_retention_days: null,
    effective_audit_log_retention_days: null,
    ...rest,
  } as GovernancePolicyResponse;
}
