import type {
  BotInstallation,
  BotInstallationConfig,
  BotUsage,
} from "@/lib/api/bots";
import { normalizeApiError } from "@/lib/api/errors";

export function apiError(status: number, detail: unknown = null) {
  return normalizeApiError({
    status,
    payload: detail === null ? null : { detail },
    requestId: "req-123",
  });
}

export const INSTALLATION: BotInstallation = {
  id: "inst-1",
  organization_id: "org-1",
  provider: "slack",
  external_workspace_id: "T-1",
  external_tenant_id: null,
  external_team_id: null,
  display_name: "Acme Slack",
  status: "enabled",
  default_source_scope: null,
  config: {},
  credential: {
    configured: true,
    fingerprint: "abc",
    encryption_key_id: null,
    encryption_algorithm: null,
    scopes: [],
    expires_at: null,
  },
  created_at: "2026-11-01T00:00:00Z",
  updated_at: "2026-11-01T00:00:00Z",
};

export const DEFAULT_CONFIG: BotInstallationConfig = {
  channel_scopes: [],
  allowed_scope_modes: ["all", "collection", "documents", "none"],
  require_channel_mapping: false,
};

export const USAGE: BotUsage = {
  installation_id: "inst-1",
  days: 30,
  since: "2026-10-29T00:00:00Z",
  totals: { requested: 4, completed: 3, rejected_scope: 1, custom_outcome: 1 },
  total_requests: 4,
  distinct_users: 2,
  last_activity_at: "2026-11-27T10:00:00Z",
  daily: [],
};
