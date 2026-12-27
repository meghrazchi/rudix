import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiClientError } from "@/lib/api/errors";
import {
  clearAuthSensitiveQueryState,
  createAppQueryClient,
  invalidateAfterMutation,
  queryKeys,
  registerAppQueryClient,
  type FrontendMutationKind,
} from "@/lib/api/query";

type Fn = (...args: unknown[]) => unknown;

function resolvePath(path: string): Fn {
  let node: unknown = queryKeys;
  for (const part of path.split(".")) {
    node = (node as Record<string, unknown>)[part];
  }
  return node as Fn;
}

const originalEnv = { ...process.env };

afterEach(() => {
  vi.unstubAllEnvs();
  process.env = { ...originalEnv };
});

function apiError(retryable: boolean): ApiClientError {
  return new ApiClientError({
    status: retryable ? 503 : 400,
    code: "x",
    message: "m",
    details: null,
    requestId: null,
    userMessage: "u",
    actionMessage: null,
    retryable,
  });
}

describe("createAppQueryClient", () => {
  function retryFn(client: QueryClient) {
    return client.getDefaultOptions().queries?.retry as (
      failureCount: number,
      error: unknown,
    ) => boolean;
  }

  it("uses development defaults when the env is unset", () => {
    delete process.env.NEXT_PUBLIC_QUERY_RETRY_COUNT;
    delete process.env.NEXT_PUBLIC_QUERY_STALE_TIME_MS;
    vi.stubEnv("NODE_ENV", "development");
    const client = createAppQueryClient();
    const options = client.getDefaultOptions();
    expect(options.queries?.staleTime).toBe(10_000);
    expect(options.queries?.refetchOnWindowFocus).toBe(false);
    expect(options.mutations?.retry).toBe(0);
    const retry = retryFn(client);
    expect(retry(0, new Error("boom"))).toBe(true);
    expect(retry(1, new Error("boom"))).toBe(false);
  });

  it("uses production defaults", () => {
    delete process.env.NEXT_PUBLIC_QUERY_RETRY_COUNT;
    delete process.env.NEXT_PUBLIC_QUERY_STALE_TIME_MS;
    vi.stubEnv("NODE_ENV", "production");
    const client = createAppQueryClient();
    expect(client.getDefaultOptions().queries?.staleTime).toBe(30_000);
    const retry = retryFn(client);
    expect(retry(1, new Error("boom"))).toBe(true);
    expect(retry(2, new Error("boom"))).toBe(false);
  });

  it("honours valid env overrides and ignores invalid ones", () => {
    process.env.NEXT_PUBLIC_QUERY_RETRY_COUNT = "3";
    process.env.NEXT_PUBLIC_QUERY_STALE_TIME_MS = "0";
    let client = createAppQueryClient();
    expect(client.getDefaultOptions().queries?.staleTime).toBe(0);
    expect(retryFn(client)(2, new Error("x"))).toBe(true);
    expect(retryFn(client)(3, new Error("x"))).toBe(false);

    vi.stubEnv("NODE_ENV", "development");
    process.env.NEXT_PUBLIC_QUERY_RETRY_COUNT = "abc";
    process.env.NEXT_PUBLIC_QUERY_STALE_TIME_MS = "-5";
    client = createAppQueryClient();
    expect(client.getDefaultOptions().queries?.staleTime).toBe(10_000);
    expect(retryFn(client)(0, new Error("x"))).toBe(true);
    expect(retryFn(client)(1, new Error("x"))).toBe(false);
  });

  it("only retries API errors that are marked retryable", () => {
    process.env.NEXT_PUBLIC_QUERY_RETRY_COUNT = "2";
    const retry = retryFn(createAppQueryClient());
    expect(retry(0, apiError(true))).toBe(true);
    expect(retry(0, apiError(false))).toBe(false);
    expect(retry(2, apiError(true))).toBe(false);
  });
});

describe("registered query client", () => {
  let client: QueryClient;
  let unregister: () => void;

  beforeEach(() => {
    client = new QueryClient();
    unregister = registerAppQueryClient(client);
  });

  afterEach(() => {
    unregister();
    client.clear();
  });

  it("clears cached data on sign-out", async () => {
    client.setQueryData(["secret"], { v: 1 });
    await clearAuthSensitiveQueryState();
    expect(client.getQueryData(["secret"])).toBeUndefined();
  });

  it("does not clear a client after it was unregistered", async () => {
    client.setQueryData(["keep"], 1);
    unregister();
    await clearAuthSensitiveQueryState();
    expect(client.getQueryData(["keep"])).toBe(1);
  });

  it("ignores unregistering a client that was already replaced", async () => {
    const other = new QueryClient();
    const unregisterOther = registerAppQueryClient(other);
    unregister();
    other.setQueryData(["other"], 2);
    await clearAuthSensitiveQueryState();
    expect(other.getQueryData(["other"])).toBeUndefined();
    unregisterOther();
    other.clear();
  });
});

// [path, leading args, expected key prefix]; every one also takes optional params.
const PARAM_KEYS: Array<[string, unknown[], unknown[]]> = [
  ["collections.list", [], ["collections", "list"]],
  ["collections.documents", ["c1"], ["collections", "documents", "c1"]],
  ["documents.list", [], ["documents", "list"]],
  ["documents.chunks", ["d1"], ["documents", "chunks", "d1"]],
  ["chat.sessionsQuery", [], ["chat", "sessions"]],
  ["agent.runs", [], ["agent", "runs"]],
  ["agent.approvals", [], ["agent", "approvals"]],
  ["workflowPlanner.preview", [], ["workflow-planner", "preview"]],
  ["evaluations.setQuestions", ["s1"], ["evaluations", "set-questions", "s1"]],
  ["evaluations.run", ["r1"], ["evaluations", "run", "r1"]],
  ["evaluations.runs", [], ["evaluations", "runs"]],
  ["evaluations.compare", ["a", "b"], ["evaluations", "compare", "a", "b"]],
  ["graph.entities", [], ["graph", "entities"]],
  ["graph.entity", ["e1"], ["graph", "entity", "e1"]],
  ["graph.relationships", [], ["graph", "relationships"]],
  ["graph.neighbors", ["e1"], ["graph", "neighbors", "e1"]],
  ["admin.usage", [], ["admin", "usage"]],
  ["admin.dashboard", [], ["admin", "usage-dashboard"]],
  ["admin.stageCosts", [], ["admin", "usage-stage-costs"]],
  ["admin.auditLogs", [], ["admin", "audit-logs"]],
  ["admin.observability", [], ["admin", "observability"]],
  ["admin.trustAnalytics", [], ["admin", "trust-analytics"]],
  ["admin.sourceHealthSources", [], ["admin", "source-health", "sources"]],
  ["admin.usageAdoptionSummary", [], ["admin", "usage-adoption", "summary"]],
  ["admin.usageAdoptionCharts", [], ["admin", "usage-adoption", "charts"]],
  ["admin.usageAdoptionUsers", [], ["admin", "usage-adoption", "users"]],
  [
    "admin.permissionsAccessSummary",
    [],
    ["admin", "permissions-access", "summary"],
  ],
  [
    "admin.permissionsAccessCharts",
    [],
    ["admin", "permissions-access", "charts"],
  ],
  ["admin.permissionsAccessRows", [], ["admin", "permissions-access", "rows"]],
  ["admin.providerObservability", [], ["admin", "provider-observability"]],
  ["admin.orgMemoryWorkflows", [], ["admin", "memory", "workflows"]],
  ["admin.failedJobs", [], ["admin", "failed-jobs"]],
  ["admin.incidents", [], ["admin", "incidents"]],
  ["admin.mcpAuditEvents", [], ["admin", "mcp", "audit-events"]],
  ["admin.portabilityJobs", [], ["admin", "portability", "jobs"]],
  ["orgMemory.workflows", [], ["memory", "workflows"]],
  ["ragProfiles.list", [], ["rag-profiles", "list"]],
  [
    "modelProviderSettings.changeLog",
    [],
    ["model-provider-settings", "change-log"],
  ],
  ["quotas.overrides", [], ["quotas", "overrides"]],
  ["quotas.changeLog", [], ["quotas", "change-log"]],
  ["promptTemplates.list", [], ["prompt-templates", "list"]],
  ["notifications.list", [], ["notifications", "list"]],
  ["feedbackReview.list", [], ["feedback-review", "list"]],
  ["team.members", [], ["team", "members"]],
  ["security.auditEvents", [], ["security", "audit-events"]],
  ["queryAnalytics.summary", [], ["query-analytics", "summary"]],
  ["queryAnalytics.trends", [], ["query-analytics", "trends"]],
  ["queryAnalytics.gaps", [], ["query-analytics", "gaps"]],
  ["aiResponsePolicy.list", [], ["admin", "ai-response-policy", "list"]],
  ["aiResponsePolicy.logs", [], ["admin", "ai-response-policy", "logs"]],
  [
    "connectorDiscovery",
    ["c1", "p1", "sites"],
    ["connectors", "discovery", "c1", "p1", "sites"],
  ],
];

const PLAIN_KEYS: Array<[string, unknown[], unknown[]]> = [
  ["collections.detail", ["c1"], ["collections", "detail", "c1"]],
  ["collections.policy", ["c1"], ["collections", "policy", "c1"]],
  ["documents.detail", ["d1"], ["documents", "detail", "d1"]],
  ["documents.status", ["d1"], ["documents", "status", "d1"]],
  ["documents.versions", ["d1"], ["documents", "versions", "d1"]],
  ["chat.session", ["s1"], ["chat", "session", "s1"]],
  ["chat.sessionMessages", ["s1"], ["chat", "session-messages", "s1"]],
  ["agent.run", ["r1"], ["agent", "run", "r1"]],
  ["agent.trace", ["r1"], ["agent", "trace", "r1"]],
  ["evaluations.setVersions", ["s1"], ["evaluations", "set-versions", "s1"]],
  [
    "evaluations.setValidation",
    ["s1"],
    ["evaluations", "set-validation", "s1"],
  ],
  [
    "evaluations.languageBreakdown",
    ["r1"],
    ["evaluations", "language-breakdown", "r1"],
  ],
  [
    "evaluations.languageCoverage",
    ["s1"],
    ["evaluations", "language-coverage", "s1"],
  ],
  ["graph.documentInsights", ["d1"], ["graph", "document-insights", "d1"]],
  ["pipeline.run", ["r1"], ["pipeline", "run", "r1"]],
  ["pipeline.node", ["r1", "n1"], ["pipeline", "node", "r1", "n1"]],
  [
    "admin.sourceHealthError",
    ["file", "s1"],
    ["admin", "source-health", "error", "file", "s1"],
  ],
  [
    "admin.agentPolicyEffective",
    ["r1"],
    ["admin", "agent-policy", "effective", "r1"],
  ],
  ["admin.failedJobDetail", ["j1"], ["admin", "failed-jobs", "j1"]],
  ["admin.incidentDetail", ["i1"], ["admin", "incidents", "i1"]],
  [
    "admin.webhookDeliveries",
    ["w1"],
    ["admin", "webhooks", "w1", "deliveries"],
  ],
  ["orgMemory.workflow", ["w1"], ["memory", "workflow", "w1"]],
  ["ragProfiles.detail", ["p1"], ["rag-profiles", "detail", "p1"]],
  ["ragProfiles.versions", ["p1"], ["rag-profiles", "versions", "p1"]],
  ["ragProfiles.resolve", ["c1"], ["rag-profiles", "resolve", "c1"]],
  ["ragProfiles.resolve", [], ["rag-profiles", "resolve", ""]],
  ["modelProfiles.detail", ["chat"], ["model-profiles", "detail", "chat"]],
  [
    "promptTemplates.detail",
    ["answer_generation"],
    ["prompt-templates", "detail", "answer_generation"],
  ],
  [
    "promptTemplates.evalResults",
    ["answer_generation", 3],
    ["prompt-templates", "eval-results", "answer_generation", 3],
  ],
  ["topBar.notifications", ["/n"], ["top-bar", "notifications", "/n"]],
  ["feedbackReview.detail", ["r1"], ["feedback-review", "detail", "r1"]],
  ["billing.usage", ["7d"], ["billing", "usage", "7d"]],
  ["billing.usage", [], ["billing", "usage", "30d"]],
  [
    "metadata.fields",
    [true],
    ["metadata", "fields", { includeInactive: true }],
  ],
  ["metadata.fields", [], ["metadata", "fields", { includeInactive: false }]],
  ["metadata.field", ["f1"], ["metadata", "field", "f1"]],
  ["metadata.documentValues", ["d1"], ["metadata", "document", "d1"]],
  ["metadata.audit", ["d1"], ["metadata", "audit", "d1"]],
  ["connectorConnection", ["c1"], ["connectors", "connections", "c1"]],
  [
    "connectorPermissionReview",
    ["c1"],
    ["connectors", "permission-review", "c1"],
  ],
  ["connectorSyncJobs", ["c1"], ["connectors", "c1", "sync-jobs"]],
  ["connectorSyncRuns", ["c1"], ["connectors", "c1", "sync-runs"]],
  ["connectorSyncRun", ["r1"], ["connectors", "sync-runs", "r1"]],
  [
    "connectorConflicts",
    ["c1", "open"],
    ["connectors", "c1", "conflicts", "open"],
  ],
  ["connectorConflicts", ["c1"], ["connectors", "c1", "conflicts", "all"]],
  ["connectorConflictsRoot", ["c1"], ["connectors", "c1", "conflicts"]],
  ["connectorProvider", ["g"], ["connectors", "providers", "g"]],
  [
    "aiResponsePolicy.detail",
    ["p1"],
    ["admin", "ai-response-policy", "detail", "p1"],
  ],
  ["realtime.agentRuns", undefined as never, ["agent", "runs"]],
  [
    "documentViews.collectionPicker",
    ["q", 20],
    ["documents", "collection-picker", "q", 20],
  ],
  [
    "collectionViews.picker",
    ["scope", "n"],
    ["collections", "scope", { search: "n" }],
  ],
  ["collectionViews.documentMembership", ["d1"], ["collections", "doc", "d1"]],
  [
    "collectionViews.allDocuments",
    ["c1"],
    ["collections", "documents", "c1", { limit: 200, offset: 0 }, "all"],
  ],
  [
    "teamMemberPicker",
    ["scope", "s"],
    ["team", "members", "scope", { search: "s" }],
  ],
  [
    "documents.passage",
    ["d1", "k1", 3, 9],
    ["documents", "passage", "d1", "k1", 3, 9],
  ],
  [
    "adminServiceAccounts.tokens",
    ["a1"],
    ["admin", "service_accounts", "a1", "tokens"],
  ],
  [
    "adminTeam.members",
    [10, 20, "s", "admin", "active"],
    ["admin", "team", "members", 10, 20, "s", "admin", "active"],
  ],
  [
    "adminPermissions.resourceAccess",
    ["grant", "document", "active"],
    ["admin", "permissions", "grants", "document", "active"],
  ],
  [
    "adminPermissions.resourceAccess",
    ["deny", "document", "active"],
    ["admin", "permissions", "denies", "document", "active"],
  ],
  [
    "adminPermissions.conflict",
    ["c1"],
    ["admin", "permissions", "conflicts", "c1"],
  ],
  [
    "adminPermissions.conflictList",
    ["high", "open", "document"],
    ["admin", "permissions", "conflicts", "high", "open", "document"],
  ],
  [
    "adminBots.channelScopes",
    ["i1"],
    ["admin", "bots", "channel-scopes", "i1"],
  ],
  ["adminBots.mappings", ["i1"], ["admin", "bots", "mappings", "i1"]],
  ["adminBots.usage", ["i1", 7], ["admin", "bots", "usage", "i1", 7]],
  [
    "adminEmail.deliveryLogs",
    [{ limit: 5 }],
    ["admin", "email", "delivery-logs", { limit: 5 }],
  ],
];

describe("queryKeys", () => {
  it.each(PARAM_KEYS)(
    "%s builds a stable key with and without params",
    (path, lead, prefix) => {
      const fn = resolvePath(path);
      expect(fn(...lead)).toEqual([...prefix, {}]);
      expect(fn(...lead, { page: 2 })).toEqual([...prefix, { page: 2 }]);
    },
  );

  it.each(PLAIN_KEYS)("%s builds the expected key", (path, args, expected) => {
    const target = resolvePath(path);
    const value =
      typeof target === "function" ? target(...(args ?? [])) : target;
    expect(value).toEqual(expected);
  });

  it("keeps the documented static prefixes", () => {
    expect(queryKeys.collections.all).toEqual(["collections"]);
    expect(queryKeys.chat.sessions).toEqual(["chat", "sessions"]);
    expect(queryKeys.auth.effectivePermissions).toEqual([
      "auth",
      "effective-permissions",
    ]);
  });
});

describe("invalidateAfterMutation", () => {
  const dashboardQuery = { queryKey: ["dashboard", "x"] };
  const otherQuery = { queryKey: ["documents", "list"] };

  async function run(kind: FrontendMutationKind) {
    const client = new QueryClient();
    const spy = vi.spyOn(client, "invalidateQueries").mockResolvedValue();
    await invalidateAfterMutation(client, kind);
    return spy.mock.calls.map(
      (call) =>
        call[0] as {
          queryKey?: unknown[];
          predicate?: (q: { queryKey: unknown }) => boolean;
        },
    );
  }

  const KEYED: Array<[FrontendMutationKind[], unknown[][]]> = [
    [
      [
        "collection.create",
        "collection.update",
        "collection.delete",
        "collection.policy.update",
      ],
      [queryKeys.collections.all as unknown as unknown[]],
    ],
    [
      [
        "collection.document.add",
        "collection.document.remove",
        "collection.rules.refresh",
      ],
      [["collections"], ["documents"]],
    ],
    [
      ["chat.query", "agent.run", "chat.session.rename", "chat.session.delete"],
      [["chat", "sessions"]],
    ],
    [["agent.run.cancel"], [["agent"]]],
    [
      [
        "evaluation.run",
        "evaluation.set.update",
        "evaluation.set.delete",
        "evaluation.set.publish",
        "evaluation.set.duplicate",
        "evaluation.set.import",
        "evaluation.question.update",
        "evaluation.question.delete",
      ],
      [["evaluations", "sets"]],
    ],
    [
      [
        "notification.read",
        "notification.unread",
        "notification.mark-all-read",
      ],
      [["notifications"]],
    ],
    [["profile.update"], [["profile", "me"]]],
    [["profile.preferences.update"], [["profile", "preferences"]]],
    [
      [
        "organization.profile.update",
        "organization.settings.update",
        "organization.ingestion.update",
      ],
      [["organization"]],
    ],
    [
      ["team.invite", "team.role.update", "team.remove"],
      [["team"], ["auth", "effective-permissions"]],
    ],
    [
      ["security.session.revoke", "security.session.revoke-all"],
      [["security", "sessions"]],
    ],
    [["security.login-policy.update"], [["security", "login-policy"]]],
    [["billing.contact.update"], [["billing", "contact"]]],
    [
      [
        "rag-profile.create",
        "rag-profile.update",
        "rag-profile.archive",
        "rag-profile.unarchive",
        "rag-profile.set-default",
        "rag-profile.rollback",
      ],
      [["rag-profiles"]],
    ],
    [
      ["model-provider-settings.update", "model-provider-settings.reset"],
      [["model-provider-settings"]],
    ],
    [
      [
        "quota-policy.update",
        "quota-policy.reset",
        "quota-override.create",
        "quota-override.delete",
      ],
      [["quotas"]],
    ],
    [
      [
        "webhook.create",
        "webhook.update",
        "webhook.delete",
        "webhook.rotate-secret",
        "webhook.test",
      ],
      [["admin", "webhooks"]],
    ],
    [["mcp.policy.update"], [["admin", "mcp", "policy"]]],
    [["permission.refresh"], [["auth", "effective-permissions"]]],
    [
      [
        "metadata.field.create",
        "metadata.field.update",
        "metadata.field.delete",
      ],
      [["metadata"]],
    ],
    [
      ["metadata.document.set", "metadata.bulk-set"],
      [["metadata"], ["documents"]],
    ],
    [
      [
        "ai-response-policy.create",
        "ai-response-policy.update",
        "ai-response-policy.delete",
        "ai-response-policy.activate",
        "ai-response-policy.deactivate",
        "ai-response-policy.collection-override.upsert",
        "ai-response-policy.collection-override.delete",
      ],
      [["admin", "ai-response-policy"]],
    ],
  ];

  for (const [kinds, expected] of KEYED) {
    for (const kind of kinds) {
      it(`${kind} invalidates exactly the expected queries`, async () => {
        const calls = await run(kind);
        expect(calls.map((c) => c.queryKey)).toEqual(expected);
      });
    }
  }

  it.each([
    "document.upload",
    "document.delete",
    "document.reindex",
    "document.graph.reindex",
  ] as FrontendMutationKind[])(
    "%s refreshes documents, pipeline, dashboards and usage",
    async (kind) => {
      const calls = await run(kind);
      expect(calls).toHaveLength(4);
      expect(calls[0].queryKey).toEqual(["documents"]);
      expect(calls[1].queryKey).toEqual(["pipeline"]);
      expect(calls[2].predicate?.(dashboardQuery)).toBe(true);
      expect(calls[2].predicate?.(otherQuery)).toBe(false);
      expect(calls[2].predicate?.({ queryKey: "dashboard" })).toBe(false);
      expect(calls[3].queryKey).toEqual(["admin", "usage", {}]);
    },
  );

  it.each([
    "rag-profile.override.set",
    "rag-profile.override.delete",
  ] as FrontendMutationKind[])(
    "%s refreshes overrides and resolved profiles",
    async (kind) => {
      const calls = await run(kind);
      expect(calls).toHaveLength(2);
      expect(calls[0].queryKey).toEqual(["rag-profiles", "overrides"]);
      expect(
        calls[1].predicate?.({ queryKey: ["rag-profiles", "resolve", "c1"] }),
      ).toBe(true);
      expect(
        calls[1].predicate?.({ queryKey: ["rag-profiles", "list", {}] }),
      ).toBe(false);
      expect(calls[1].predicate?.({ queryKey: ["other", "resolve"] })).toBe(
        false,
      );
      expect(calls[1].predicate?.({ queryKey: "rag-profiles" })).toBe(false);
    },
  );

  it("does nothing for kinds without a mapped cache", async () => {
    const calls = await run("unmapped.kind" as FrontendMutationKind);
    expect(calls).toEqual([]);
  });
});
