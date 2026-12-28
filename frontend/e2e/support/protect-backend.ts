import type { Page } from "@playwright/test";

import { mockCorsHeaders } from "./mock-cors";

/**
 * A mocked API for the Protect area (R19-10, R19-12): it keeps the changes a
 * test makes, so the page shows them after a refresh. Synthetic data only.
 */

export const PROTECT_SESSION = {
  userId: "7a3d1c52-0f5b-4f0e-9b9f-0c5b8f6f7a11",
  email: "owner@example.com",
  role: "owner",
  organizationId: "c8ae2f17-c58e-499e-88bf-e6b0a8648c21",
  organizationName: "Rudix E2E Org",
  accessToken: "e2e-access-token",
  refreshToken: "e2e-refresh-token",
};

export type ProtectRequest = {
  method: string;
  path: string;
  query: URLSearchParams;
  body: Record<string, unknown> | null;
};
type Row = Record<string, unknown> & { id: string };

const issue = (id: string, title: string, severity: string): Row => ({
  id,
  title,
  detector: "broad_sharing",
  threat_type: "broad_sharing",
  severity,
  status: "open",
  source: "agent",
  policy_id: "policy-1",
  actor_label: `Person ${id.slice(-1)}`,
  assignee: null,
  first_seen_at: "2026-12-20T09:00:00Z",
  last_seen_at: "2026-12-20T09:05:00Z",
  event_count: 2,
  resource_count: 1,
  out_of_scope_resource_count: 0,
  actor: { user_id: "user-2", display_name: "Test Person" },
  agent_run_id: null,
  chat_session_id: null,
  resolution_note: null,
  resolved_at: null,
  resources: [
    { document_id: "doc-1", title: "Price list.pdf", out_of_scope: false },
  ],
  hidden_resource_count: 0,
  notes: [],
});

const int = (minimum: number, maximum: number) => ({
  type: "integer",
  minimum,
  maximum,
});
const DETECTORS = [
  {
    key: "mass_destructive_writes",
    available: true,
    default_severity: "high",
    default_thresholds: { window_minutes: 30, max_operations: 10 },
    threshold_schema: {
      properties: {
        window_minutes: int(1, 1440),
        max_operations: int(1, 1000),
      },
    },
    actions: ["record", "alert", "require_approval", "block"],
  },
  {
    key: "data_harvesting",
    available: true,
    default_severity: "medium",
    default_thresholds: { window_minutes: 240, max_documents: 50 },
    threshold_schema: {
      properties: { window_minutes: int(1, 1440), max_documents: int(1, 5000) },
    },
    actions: ["record", "alert"],
  },
];

const finding = (id: string, name: string, overShared: boolean): Row => ({
  id,
  document_id: `doc-${id}`,
  document_name: name,
  document_restricted_from_ai: overShared,
  detector_id: "detector-1",
  detector_name: "Contract numbers",
  match_count: 4,
  confidence: "high",
  locations: [{ page: 2, chunk_index: null, count: 4 }],
  status: "open",
  over_shared: overShared,
  last_seen_at: "2026-12-20T09:00:00Z",
});

export type ProtectBackend = { requests: ProtectRequest[]; issues: Row[] };

export async function installProtectBackend(
  page: Page,
  permissions = [
    "ai_security:view",
    "ai_security:manage",
    "ai_security:view_content",
    "collections:view",
  ],
): Promise<ProtectBackend> {
  const requests: ProtectRequest[] = [];
  const issues = [
    issue("issue-1", "Sensitive content shared by link", "critical"),
    issue("issue-2", "Sensitive content sent to a channel", "medium"),
  ];
  const policies: Row[] = [
    {
      id: "policy-1",
      name: "Broad sharing",
      detector: "broad_sharing",
      is_builtin: true,
      enabled: true,
      severity: "high",
      thresholds: { window_minutes: 60 },
      applies_to: "all",
      action: "record",
      version: 1,
    },
  ];
  const findings = [
    finding("finding-1", "Supplier contract.pdf", true),
    finding("finding-2", "Meeting notes.docx", false),
  ];
  const days = ["2026-12-19", "2026-12-20"];
  const period = {
    first_day: days[0],
    last_day: days[1],
    days_without_data: 1,
  };
  const list = (items: unknown[]) => ({ items, next_cursor: null });

  const respond = ({ method, path, query, body }: ProtectRequest): unknown => {
    const route = `${method} ${path}`;
    const change = (rows: Row[]) =>
      Object.assign(rows.find((row) => path.includes(row.id)) ?? {}, body);
    const matching = (rows: Row[]) =>
      list(
        rows.filter((row) =>
          ["status", "severity", "over_shared"].every(
            (name) => !query.has(name) || String(row[name]) === query.get(name),
          ),
        ),
      );
    if (path.startsWith("/ai-security/issues/")) {
      if (path.endsWith("/timeline")) {
        const shown = query.get("include_content") === "true";
        return {
          steps: [
            {
              event_id: "event-1",
              sequence: 1,
              occurred_at: "2026-12-20T09:00:00Z",
              tag: "sensitive_data_access",
              available: true,
              kind: "retrieve",
              surface: "web",
              outcome: "succeeded",
              tool_name: null,
              destination_type: null,
              audience_kind: null,
              audience_size: null,
              document_count: 1,
              sensitive_finding_count: 4,
              documents: [{ document_id: "doc-1", title: "Price list.pdf" }],
              content: shown
                ? {
                    prompt: "Which prices do we offer?",
                    answer: null,
                    tool_arguments: null,
                    tool_output: null,
                    truncated: false,
                  }
                : null,
            },
          ],
          next_cursor: null,
        };
      }
      if (path.endsWith("/notes")) {
        const note = {
          id: `note-${requests.length}`,
          author: { user_id: PROTECT_SESSION.userId, display_name: "Owner" },
          body: body?.body,
          created_at: "2026-12-20T10:00:00Z",
        };
        const target = issues.find((row) => path.includes(row.id));
        (target?.notes as unknown[]).push(note);
        return note;
      }
      return method === "PATCH"
        ? change(issues)
        : issues.find((row) => path.endsWith(row.id));
    }
    if (route.startsWith("PATCH /data-scan/findings/")) return change(findings);
    switch (route) {
      case "GET /auth/effective-permissions":
        return { permissions };
      case "GET /ai-security/notice":
        return { show: true, event_retention_days: 90 };
      case "GET /ai-security/settings":
        return {
          monitoring_enabled: true,
          event_retention_days: 90,
          issue_retention_days: 365,
          event_retention_is_default: true,
          issue_retention_is_default: true,
          show_monitoring_notice: true,
        };
      case "GET /ai-security/issues":
        return matching(issues);
      case "GET /ai-security/policies":
        return {
          items: policies,
          detectors: DETECTORS,
          inline_guard_enabled: true,
        };
      case "POST /ai-security/policies": {
        const created = {
          ...body,
          id: "policy-2",
          is_builtin: false,
          version: 1,
        };
        policies.push(created);
        return created;
      }
      case "GET /ai-security/insights/trends":
        return {
          ...period,
          total: 2,
          by_threat_type: { broad_sharing: 2 },
          days: [
            {
              day: days[0],
              state: "no_data",
              issues: null,
              by_threat_type: null,
            },
            {
              day: days[1],
              state: "data",
              issues: 2,
              by_threat_type: { broad_sharing: 2 },
            },
          ],
        };
      case "GET /ai-security/insights/topics":
        return {
          ...period,
          total: 1,
          days: [
            { day: days[0], state: "no_data", high: null, medium: null },
            { day: days[1], state: "data", high: 1, medium: 0 },
          ],
          topics: [
            { topic_id: "topic-1", name: "Mergers", high: 1, medium: 0 },
          ],
        };
      case "GET /ai-security/insights/agents":
        return {
          ...period,
          total: 2,
          sources: [
            {
              source: "agent",
              issues: 2,
              policies: [
                {
                  policy_id: "policy-1",
                  name: "Broad sharing",
                  detector: "broad_sharing",
                  issues: 2,
                },
              ],
            },
          ],
        };
      case "GET /content-detectors":
        return {
          items: [
            {
              id: "detector-1",
              kind: "regex",
              name: "Contract numbers",
              config: {},
              enabled: true,
              blocks_answers: false,
              version: 1,
            },
          ],
        };
      case "GET /data-scan/policies":
        return {
          enforced: false,
          items: [
            {
              id: "scan-1",
              name: "Contracts",
              enabled: true,
              detector_ids: ["detector-1"],
              scope: "all",
              collection_ids: [],
              source_ids: [],
              action: "warn",
              min_findings: 1,
              min_confidence: "medium",
              version: 1,
            },
          ],
        };
      case "GET /data-scan/findings":
        return matching(findings);
      case "GET /data-scan/insights":
        return {
          documents_total: 10,
          documents_scanned: 9,
          documents_restricted: 1,
          documents_over_shared: 1,
          documents_failed: 1,
          oldest_scan_at: null,
          last_full_scan_at: "2026-12-20T09:00:00Z",
          active_rescan: null,
          by_detector: [
            {
              detector_id: "detector-1",
              name: "Contract numbers",
              findings: 2,
              over_shared: 1,
            },
          ],
          by_collection: [
            { collection_id: "col-1", name: "Purchasing", documents: 2 },
          ],
        };
      case "GET /data-scopes":
        return list([
          {
            id: "label-1",
            scope_type: "customer",
            scope_value: "acme",
            display_name: "Acme",
            is_active: true,
          },
        ]);
      default:
        return method === "GET"
          ? { items: [], total: 0, limit: 20, offset: 0, next_cursor: null }
          : {};
    }
  };

  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    if (request.method() === "OPTIONS") {
      await route.fulfill({ status: 200, headers: mockCorsHeaders(request) });
      return;
    }
    const url = new URL(request.url());
    const call: ProtectRequest = {
      method: request.method(),
      path: url.pathname.replace(/^.*\/api\/v1/, ""),
      query: url.searchParams,
      body: request.postData()
        ? (request.postDataJSON() as Record<string, unknown>)
        : null,
    };
    requests.push(call);
    await route.fulfill({
      status: 200,
      headers: {
        "content-type": "application/json",
        ...mockCorsHeaders(request),
      },
      body: JSON.stringify(respond(call)),
    });
  });
  return { requests, issues };
}

export async function seedProtectSession(page: Page): Promise<void> {
  await page.addInitScript(
    (payload) =>
      window.localStorage.setItem("rudix.session.v1", JSON.stringify(payload)),
    PROTECT_SESSION,
  );
}
