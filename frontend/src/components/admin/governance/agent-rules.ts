import {
  DEFAULT_PROVIDER_SECURITY,
  type GovernancePolicyResponse,
  type GovernancePolicyUpdateRequest,
} from "@/lib/api/admin-governance";

/** The agent permissions while they are edited. */
export type AgentRules = {
  agents: boolean;
  changes: boolean;
  tools: string[];
  localOnly: boolean;
  fallback: boolean;
  providers: string;
  adminOnly: boolean;
  logsStayLocal: boolean;
};

/** What gets less safe with the save; the person has to confirm it. */
export type Risk = "changes" | "cloud";

const words = (text: string) => [
  ...new Set(
    text
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean),
  ),
];

export function toRules({ policy }: GovernancePolicyResponse): AgentRules {
  const models = policy.provider_security ?? DEFAULT_PROVIDER_SECURITY;
  return {
    agents: policy.agentic_mode_enabled,
    changes: policy.allow_side_effect_tools,
    tools: policy.allowed_tool_names,
    localOnly: models.local_only_mode,
    fallback: models.cloud_fallback_allowed,
    providers: models.allowed_provider_profiles.join(", "),
    adminOnly: models.admin_only_model_selection,
    logsStayLocal: models.retention_warning_acknowledged,
  };
}

/** Names of the allowed tools that can change something. */
function changing(data: GovernancePolicyResponse, names: readonly string[]) {
  return data.tool_catalog
    .filter((tool) => tool.effect_policy === "side_effect")
    .map((tool) => tool.name)
    .filter((name) => names.includes(name));
}

export function toRequest(
  data: GovernancePolicyResponse,
  rules: AgentRules,
): GovernancePolicyUpdateRequest {
  const blocked = rules.changes ? [] : changing(data, rules.tools);
  const risks = risksOf(data, rules);
  return {
    agentic_mode_enabled: rules.agents,
    allow_side_effect_tools: rules.changes,
    // Tools that change things need the permission above; the server refuses them without it.
    allowed_tool_names: rules.tools.filter((name) => !blocked.includes(name)),
    provider_security: {
      local_only_mode: rules.localOnly,
      cloud_fallback_allowed: rules.fallback,
      allowed_provider_profiles: words(rules.providers),
      admin_only_model_selection: rules.adminOnly,
      retention_warning_acknowledged: rules.localOnly && rules.logsStayLocal,
    },
    // The server also asks for this when such a tool is only taken away.
    side_effect_warning_acknowledged:
      risks.includes("changes") ||
      changing(data, data.policy.allowed_tool_names).length > 0,
    cloud_fallback_warning_acknowledged: risks.includes("cloud"),
  };
}

export function risksOf(
  data: GovernancePolicyResponse,
  rules: AgentRules,
): Risk[] {
  const now = toRules(data);
  const before = now.changes ? changing(data, now.tools) : [];
  const after = rules.changes ? changing(data, rules.tools) : [];
  const risks: Risk[] = [];
  if (
    (rules.changes && !now.changes) ||
    after.some((name) => !before.includes(name))
  ) {
    risks.push("changes");
  }
  if (
    (now.localOnly && !rules.localOnly) ||
    (!now.fallback && rules.fallback)
  ) {
    risks.push("cloud");
  }
  return risks;
}
