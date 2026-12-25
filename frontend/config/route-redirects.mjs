// Old addresses of pages that moved in UI-02. Kept for at least one release.
// Next.js passes the query string of the request on, so deep links such as
// `/admin/documents/deletion?highlight=<id>` keep working. The redirects are
// temporary (307): a permanent one would stay in browsers after a rollback.

/** @type {readonly (readonly [string, string])[]} */
export const MOVED_ROUTES = [
  ["/dashboard", "/insights"],
  ["/library", "/documents"],

  ["/admin/team", "/admin/people/members"],
  ["/admin/roles", "/admin/people/roles"],
  ["/admin/permissions", "/admin/people/roles?tab=access"],
  ["/admin/access-debugger", "/admin/people/access"],
  ["/admin/permissions-access", "/admin/people/access?tab=report"],
  ["/admin/sso", "/admin/people/sso"],
  ["/admin/scim", "/admin/people/sso?tab=provisioning"],

  ["/admin/failed-jobs", "/admin/sources/processing?tab=failed"],
  ["/admin/documents/deletion", "/admin/sources/processing?tab=deletions"],
  ["/admin/taxonomy", "/admin/sources/metadata"],
  ["/admin/source-health", "/admin/sources/health"],
  ["/admin/freshness-thresholds", "/admin/sources/health?tab=rules"],
  ["/admin/verified-answers", "/admin/sources/verified-answers"],
  ["/admin/memory", "/admin/sources/memory"],

  ["/admin/model-provider", "/admin/ai/models"],
  ["/admin/model-keys", "/admin/ai/models?tab=keys"],
  ["/admin/model-diagnostics", "/admin/ai/models?tab=diagnostics"],
  ["/admin/agent-policy", "/admin/ai/agents"],
  ["/admin/chat-tools", "/admin/ai/agents?tab=tools"],
  ["/admin/governance", "/admin/ai/agents?tab=approvals"],
  ["/admin/mcp", "/admin/ai/agents?tab=external"],
  ["/admin/bots", "/admin/ai/bots"],

  ["/admin/usage", "/admin/insights/usage"],
  ["/admin/usage-adoption", "/admin/insights/adoption"],
  ["/admin/trust-analytics", "/admin/insights/quality"],
  ["/admin/query-analytics", "/admin/insights/quality?tab=gaps"],
  ["/admin/feedback-review", "/admin/insights/feedback"],
  ["/admin/safety-evals", "/admin/insights/safety"],
  ["/admin/graph-observability", "/admin/insights/graph"],

  ["/admin/security-center", "/admin/security"],
  ["/admin/audit", "/admin/security/audit-log"],
  ["/admin/audit-logs", "/admin/security/audit-log"],
  ["/admin/portability", "/admin/security/data"],

  ["/admin/api-keys", "/admin/developers/api-keys"],
  ["/admin/service-accounts", "/admin/developers/service-accounts"],
  ["/admin/webhooks", "/admin/developers/webhooks"],

  ["/admin/onboarding", "/admin/organization/defaults?tab=onboarding"],
  ["/admin/quotas", "/admin/organization/limits"],
  ["/admin/email", "/admin/organization/email"],
  ["/admin/feature-flags", "/admin/organization/features"],

  ["/admin/observability", "/admin/system/health"],
  ["/admin/monitoring", "/admin/system/health?tab=services"],
  ["/admin/system-health", "/admin/system/health?tab=components"],
  ["/admin/status", "/admin/system/incidents"],
  ["/admin/vector-index", "/admin/system/search-index"],
  ["/admin/troubleshooting-bundle", "/admin/system/troubleshooting"],

  ["/settings/connectors", "/admin/sources/connectors"],
  ["/settings/connectors/new/:providerKey", "/connectors/new/:providerKey"],
  ["/settings/connectors/:connectionId", "/connectors/:connectionId"],
];

/** Rules for `redirects()` in next.config.ts. */
export function buildRouteRedirects() {
  return MOVED_ROUTES.map(([source, destination]) => ({
    source,
    destination,
    permanent: false,
  }));
}
