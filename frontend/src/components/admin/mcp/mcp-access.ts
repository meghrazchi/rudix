import { readNumber } from "@/components/admin/kit/NumberField";
import type { OrgMCPPolicy, UpdateMCPPolicyRequest } from "@/lib/api/mcp";

export const CAPABILITIES = [
  "documents.read",
  "documents.chunks.read",
  "documents.summary.read",
  "documents.compare.read",
  "pipeline.read",
  "chat.answer",
] as const;
export const CAPABILITY_ROLES = ["owner", "admin", "member", "viewer"] as const;
export type CapabilityRole = (typeof CAPABILITY_ROLES)[number];

export const NUMBERS = {
  rate_limit_requests: { min: 1, max: 10_000 },
  rate_limit_window_seconds: { min: 1, max: 3600 },
  max_chunk_chars: { min: 100, max: 1_000_000 },
  max_request_bytes: { min: 256, max: 100_000_000 },
  max_response_bytes: { min: 256, max: 100_000_000 },
} as const;
export type NumberName = keyof typeof NUMBERS;
export const NUMBER_NAMES = Object.keys(NUMBERS) as NumberName[];
/** Without a value the server has no limit; a rate limit needs its numbers. */
export const isRequired = (name: NumberName) => name.startsWith("rate_limit");

/** The rules for outside apps while they are edited; null means "all". */
export type McpAccess = {
  enabled: boolean;
  readOnly: boolean;
  hideText: boolean;
  rateLimit: boolean;
  roles: string[] | null;
  resources: string | null;
  prompts: string | null;
  collections: string[] | null;
  capabilities: Record<CapabilityRole, string[] | null>;
  numbers: Record<NumberName, string>;
};

/** What the save opens up or takes away; the person has to confirm it. */
export type McpRisk = "off" | "writes" | "text";

const byLine = (text: string | null) =>
  text === null
    ? null
    : [
        ...new Set(
          text
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean),
        ),
      ];

export function toAccess(policy: OrgMCPPolicy): McpAccess {
  return {
    enabled: policy.enabled,
    readOnly: policy.read_only,
    hideText: policy.redact_document_text,
    rateLimit: policy.rate_limit_enabled,
    roles: policy.allowed_roles,
    resources: policy.allowed_resources?.join("\n") ?? null,
    prompts: policy.allowed_prompts?.join("\n") ?? null,
    collections: policy.allowed_collections,
    capabilities: {
      owner: policy.capabilities_owner,
      admin: policy.capabilities_admin,
      member: policy.capabilities_member,
      viewer: policy.capabilities_viewer,
    },
    numbers: Object.fromEntries(
      NUMBER_NAMES.map((name) => [name, String(policy[name] ?? "")]),
    ) as Record<NumberName, string>,
  };
}

const read = (access: McpAccess, name: NumberName) =>
  readNumber(access.numbers[name], NUMBERS[name]);

export function isValid(access: McpAccess): boolean {
  return NUMBER_NAMES.every((name) => {
    const value = read(access, name);
    return value !== undefined && (value !== null || !isRequired(name));
  });
}

export function toRequest(access: McpAccess): UpdateMCPPolicyRequest {
  return {
    enabled: access.enabled,
    read_only: access.readOnly,
    redact_document_text: access.hideText,
    rate_limit_enabled: access.rateLimit,
    allowed_roles: access.roles,
    allowed_resources: byLine(access.resources),
    allowed_prompts: byLine(access.prompts),
    allowed_collections: access.collections,
    capabilities_owner: access.capabilities.owner,
    capabilities_admin: access.capabilities.admin,
    capabilities_member: access.capabilities.member,
    capabilities_viewer: access.capabilities.viewer,
    ...Object.fromEntries(
      NUMBER_NAMES.map((name) => [name, read(access, name)]),
    ),
  };
}

export function risksOf(policy: OrgMCPPolicy, access: McpAccess): McpRisk[] {
  const risks: McpRisk[] = [];
  if (policy.enabled && !access.enabled) risks.push("off");
  if (policy.read_only && !access.readOnly) risks.push("writes");
  if (policy.redact_document_text && !access.hideText) risks.push("text");
  return risks;
}
