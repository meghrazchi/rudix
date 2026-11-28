import type { components } from "@/lib/api/generated/schema";
import { isApiClientError } from "@/lib/api/errors";
import type { Served } from "@/lib/api/schema-helpers";
import { apiRequest } from "@/lib/api/request";

/**
 * Collaboration bot administration client (R09-04, v090-C1). Owner/admin only.
 *
 *   GET   /admin/bots/installations
 *   POST  /admin/bots/installations
 *   PATCH /admin/bots/installations/{id}
 *   POST  /admin/bots/slack/oauth/start
 *   PUT   /admin/bots/installations/{id}/credential
 *   GET   /admin/bots/installations/{id}/channel-scopes
 *   PUT   /admin/bots/installations/{id}/channel-scopes
 *   GET   /admin/bots/installations/{id}/mappings
 *   PUT   /admin/bots/installations/{id}/mappings
 *   GET   /admin/bots/installations/{id}/usage?days=
 *   POST  /admin/bots/installations/{id}/disconnect
 */

type Schemas = components["schemas"];

export type BotInstallation = Served<Schemas["BotInstallationResponse"]>;
export type BotInstallationList = Served<
  Schemas["BotInstallationListResponse"]
>;
export type BotInstallationCreate = Schemas["BotInstallationCreateRequest"];
export type BotCredential = Served<Schemas["BotCredentialResponse"]>;
export type BotCredentialUpdate = Schemas["BotCredentialUpdateRequest"];
export type BotInstallationConfig = Served<Schemas["BotInstallationConfig"]>;
export type BotChannelScope = Served<Schemas["BotChannelScope"]>;
export type BotScopeMode = BotInstallationConfig["allowed_scope_modes"][number];
export type BotChannelScopes = Served<Schemas["BotChannelScopesResponse"]>;
export type BotUserMapping = Served<Schemas["BotUserMappingResponse"]>;
export type BotUserMappingList = Served<Schemas["BotUserMappingListResponse"]>;
export type BotUserMappingUpsert = Schemas["BotUserMappingUpsertRequest"];
export type BotUsage = Served<Schemas["BotUsageResponse"]>;
export type BotSlackOAuthStart = Served<Schemas["BotSlackOAuthStartResponse"]>;

export const BOT_SCOPE_MODES: readonly BotScopeMode[] = [
  "all",
  "collection",
  "documents",
  "none",
];

const base = "/admin/bots";
const installationPath = (id: string) =>
  `${base}/installations/${encodeURIComponent(id)}`;

export function listBotInstallations(): Promise<BotInstallationList> {
  return apiRequest<BotInstallationList>(`${base}/installations`);
}

export function createBotInstallation(
  body: BotInstallationCreate,
): Promise<BotInstallation> {
  return apiRequest<BotInstallation>(`${base}/installations`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateBotCredential(
  installationId: string,
  body: BotCredentialUpdate,
): Promise<BotCredential> {
  return apiRequest<BotCredential>(
    `${installationPath(installationId)}/credential`,
    { method: "PUT", body: JSON.stringify(body) },
  );
}

export function startSlackOAuth(): Promise<BotSlackOAuthStart> {
  return apiRequest<BotSlackOAuthStart>(`${base}/slack/oauth/start`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export function getBotChannelScopes(
  installationId: string,
): Promise<BotChannelScopes> {
  return apiRequest<BotChannelScopes>(
    `${installationPath(installationId)}/channel-scopes`,
  );
}

export function putBotChannelScopes(
  installationId: string,
  config: BotInstallationConfig,
): Promise<BotChannelScopes> {
  return apiRequest<BotChannelScopes>(
    `${installationPath(installationId)}/channel-scopes`,
    { method: "PUT", body: JSON.stringify(config) },
  );
}

export function listBotUserMappings(
  installationId: string,
): Promise<BotUserMappingList> {
  return apiRequest<BotUserMappingList>(
    `${installationPath(installationId)}/mappings`,
  );
}

export function upsertBotUserMapping(
  installationId: string,
  body: BotUserMappingUpsert,
): Promise<BotUserMapping> {
  return apiRequest<BotUserMapping>(
    `${installationPath(installationId)}/mappings`,
    { method: "PUT", body: JSON.stringify(body) },
  );
}

export function getBotUsage(
  installationId: string,
  days: number,
): Promise<BotUsage> {
  return apiRequest<BotUsage>(`${installationPath(installationId)}/usage`, {
    query: { days },
  });
}

export function disconnectBotInstallation(
  installationId: string,
): Promise<BotInstallation> {
  return apiRequest<BotInstallation>(
    `${installationPath(installationId)}/disconnect`,
    { method: "POST" },
  );
}

/**
 * The OAuth start route returns a Slack authorize URL. Only an https URL on slack.com (or a
 * subdomain) is followed, so a tampered response can never send the admin elsewhere.
 */
export function safeSlackAuthorizeUrl(raw: string): string | null {
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  if (url.protocol !== "https:" || url.username || url.password) {
    return null;
  }
  const host = url.hostname.toLowerCase();
  if (host !== "slack.com" && !host.endsWith(".slack.com")) {
    return null;
  }
  return url.toString();
}

/** Seconds from a 429 body (`retry_after_seconds`), or null when absent. */
export function retryAfterSeconds(error: unknown): number | null {
  if (!isApiClientError(error) || error.status !== 429) {
    return null;
  }
  const details = error.details;
  if (typeof details === "object" && details !== null) {
    const value = (details as Record<string, unknown>).retry_after_seconds;
    if (typeof value === "number" && Number.isFinite(value) && value >= 0) {
      return Math.ceil(value);
    }
  }
  return null;
}

/** Stable error code from an API error's structured detail, if any. */
export function apiErrorCode(error: unknown): string | null {
  if (!isApiClientError(error)) {
    return null;
  }
  const details = error.details;
  if (typeof details === "object" && details !== null) {
    const code = (details as Record<string, unknown>).code;
    if (typeof code === "string") {
      return code;
    }
  }
  return typeof error.code === "string" ? error.code : null;
}
