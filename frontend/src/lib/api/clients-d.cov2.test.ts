import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/lib/api/request", () => ({
  apiRequest: (...args: unknown[]) => apiRequest(...args),
}));

import * as feedbackReview from "@/lib/api/feedback-review";
import * as graphObs from "@/lib/api/graph-observability";
import * as graph from "@/lib/api/graph";
import * as mcp from "@/lib/api/mcp";
import * as metadata from "@/lib/api/metadata";
import * as modelProfiles from "@/lib/api/model-profiles";
import * as diagnostics from "@/lib/api/model-provider-diagnostics";
import * as providerSettings from "@/lib/api/model-provider-settings";
import * as notifications from "@/lib/api/notification-center";
import * as onboarding from "@/lib/api/onboarding";
import * as orgMemory from "@/lib/api/org-memory";

type Call = [string, Record<string, unknown> | undefined];
function last(): Call {
  return apiRequest.mock.calls.at(-1) as Call;
}

beforeEach(() => {
  apiRequest.mockReset();
  apiRequest.mockResolvedValue({ ok: true });
});

describe("feedback-review client", () => {
  it("maps list params to API query names", async () => {
    await feedbackReview.listFeedbackReviewItems({
      status: "new",
      category: "wrong",
      workspace_id: "w",
      document_id: "d",
      model_name: "m",
      confidence_min: 0.1,
      confidence_max: 0.9,
      severity: "high",
      rating: "down",
      reason: "r",
      reviewer_id: "u",
      limit: 5,
      offset: 10,
    } as never);
    expect(last()).toEqual([
      "/feedback-review",
      {
        query: {
          status: "new",
          category: "wrong",
          workspace: "w",
          document: "d",
          model: "m",
          confidence_min: 0.1,
          confidence_max: 0.9,
          severity: "high",
          rating: "down",
          reason: "r",
          reviewer_id: "u",
          limit: 5,
          offset: 10,
        },
      },
    ]);
    await feedbackReview.listFeedbackReviewItems();
    const q = (last()[1] as { query: Record<string, unknown> }).query;
    expect(Object.values(q).every((v) => v === undefined)).toBe(true);
  });

  it("covers item endpoints", async () => {
    await feedbackReview.getFeedbackReviewItem("r/1");
    expect(last()[0]).toBe("/feedback-review/r%2F1");
    await feedbackReview.triageFeedback("f/1", { a: 1 } as never);
    expect(last()).toEqual([
      "/feedback-review/feedback/f%2F1/triage",
      { method: "POST", json: { a: 1 } },
    ]);
    await feedbackReview.updateFeedbackReviewItem("r/1", { b: 2 } as never);
    expect(last()).toEqual([
      "/feedback-review/r%2F1",
      { method: "PATCH", json: { b: 2 } },
    ]);
    await feedbackReview.convertFeedbackToEvalCase("r/1", { c: 3 } as never);
    expect(last()).toEqual([
      "/feedback-review/r%2F1/convert-to-eval",
      { method: "POST", json: { c: 3 } },
    ]);
    await feedbackReview.redactFeedbackDiagnostics("f/1");
    expect(last()).toEqual([
      "/feedback-review/feedback/f%2F1/redact",
      { method: "POST", json: {} },
    ]);
  });

  it("downloads the filtered queue with the session of the caller", async () => {
    await feedbackReview.exportFeedbackReview();
    expect(last()).toEqual([
      "/feedback-review/export",
      { query: {}, responseType: "blob" },
    ]);
    await feedbackReview.exportFeedbackReview({
      status: "new",
      category: "c",
      workspace_id: "w",
      document_id: "d",
      model_name: "m",
      confidence_min: 0,
      confidence_max: 1,
      severity: "low",
      rating: "up",
      reason: "r",
    } as never);
    expect(last()[1]).toEqual({
      query: {
        status: "new",
        category: "c",
        workspace: "w",
        document: "d",
        model: "m",
        confidence_min: 0,
        confidence_max: 1,
        severity: "low",
        rating: "up",
        reason: "r",
      },
      responseType: "blob",
    });
  });
});

describe("graph clients", () => {
  it("builds the graph observability query", async () => {
    await graphObs.getGraphObservabilitySnapshot({ from: "a", to: "b" });
    expect(last()[0]).toBe("/admin/graph/observability?from=a&to=b");
    await graphObs.getGraphObservabilitySnapshot({});
    expect(last()[0]).toBe("/admin/graph/observability");
    await graphObs.getGraphObservabilitySnapshot();
    expect(last()[0]).toBe("/admin/graph/observability");
  });

  it("passes graph entity and relationship params", async () => {
    await graph.listGraphEntities({
      query: "q",
      entity_type: "person",
      min_confidence: 0.5,
      source_document_id: "d",
      source_connector: "c",
      rel_type: "r",
      relationship_direction: "out",
      skip: 1,
      limit: 2,
    } as never);
    expect(last()).toEqual([
      "/graph/entities",
      {
        query: {
          query: "q",
          entity_type: "person",
          min_confidence: 0.5,
          source_document_id: "d",
          source_connector: "c",
          rel_type: "r",
          relationship_direction: "out",
          skip: 1,
          limit: 2,
        },
      },
    ]);
    await graph.listGraphEntities({ query: null } as never);
    expect((last()[1] as { query: { query: unknown } }).query.query).toBe(
      undefined,
    );
    await graph.listGraphEntities();
    expect(last()[0]).toBe("/graph/entities");

    await graph.getGraphEntity("e/1", {
      rel_type: "r",
      relationship_direction: "in",
      limit: 3,
    } as never);
    expect(last()).toEqual([
      "/graph/entities/e%2F1",
      { query: { rel_type: "r", relationship_direction: "in", limit: 3 } },
    ]);
    await graph.getGraphEntity("e/1");
    expect(last()[1]).toEqual({
      query: {
        rel_type: undefined,
        relationship_direction: undefined,
        limit: undefined,
      },
    });
    await graph.getDocumentGraphInsights("d/1");
    expect(last()[0]).toBe("/graph/documents/d%2F1/insights");
    await graph.getGraphStats();
    expect(last()[0]).toBe("/graph/stats");
    await graph.listGraphRelationships({
      rel_type: "r",
      min_confidence: 0.2,
      skip: 1,
      limit: 2,
    });
    expect(last()).toEqual([
      "/graph/relationships",
      { query: { rel_type: "r", min_confidence: 0.2, skip: 1, limit: 2 } },
    ]);
    await graph.listGraphRelationships();
    expect((last()[1] as { query: { skip: unknown } }).query.skip).toBe(
      undefined,
    );
    await graph.getEntityNeighbors("e/1", {
      depth: 2,
      limit: 3,
      rel_type: "r",
    });
    expect(last()).toEqual([
      "/graph/entities/e%2F1/neighbors",
      { query: { depth: 2, limit: 3, rel_type: "r" } },
    ]);
    await graph.getEntityNeighbors("e/1");
    expect(last()[1]).toEqual({
      query: { depth: undefined, limit: undefined, rel_type: undefined },
    });
  });
});

describe("mcp client", () => {
  it("normalizes a fully populated policy", async () => {
    const list = ["a", 1, "b"];
    apiRequest.mockResolvedValue({
      organization_id: "o",
      enabled: true,
      read_only: false,
      allowed_tools: list,
      capabilities_owner: list,
      capabilities_admin: list,
      capabilities_member: list,
      capabilities_viewer: list,
      rate_limit_enabled: false,
      rate_limit_requests: 5,
      rate_limit_window_seconds: 10,
      allowed_resources: list,
      allowed_prompts: list,
      allowed_collections: list,
      allowed_roles: list,
      redact_document_text: false,
      max_chunk_chars: 100,
      max_request_bytes: 200,
      max_response_bytes: 300,
      updated_by_user_id: "u",
      updated_at: "t",
    });
    const policy = await mcp.getMCPPolicy();
    expect(last()).toEqual([
      "/admin/mcp/policy",
      { method: "GET", retry: false },
    ]);
    expect(policy).toEqual({
      organization_id: "o",
      enabled: true,
      read_only: false,
      allowed_tools: ["a", "b"],
      capabilities_owner: ["a", "b"],
      capabilities_admin: ["a", "b"],
      capabilities_member: ["a", "b"],
      capabilities_viewer: ["a", "b"],
      rate_limit_enabled: false,
      rate_limit_requests: 5,
      rate_limit_window_seconds: 10,
      allowed_resources: ["a", "b"],
      allowed_prompts: ["a", "b"],
      allowed_collections: ["a", "b"],
      allowed_roles: ["a", "b"],
      redact_document_text: false,
      max_chunk_chars: 100,
      max_request_bytes: 200,
      max_response_bytes: 300,
      updated_by_user_id: "u",
      updated_at: "t",
    });
  });

  it("defaults to the restrictive policy for malformed payloads", async () => {
    apiRequest.mockResolvedValue(null);
    expect(await mcp.getMCPPolicy()).toEqual({
      organization_id: "",
      enabled: false,
      read_only: true,
      allowed_tools: null,
      capabilities_owner: null,
      capabilities_admin: null,
      capabilities_member: null,
      capabilities_viewer: null,
      rate_limit_enabled: true,
      rate_limit_requests: 30,
      rate_limit_window_seconds: 60,
      allowed_resources: null,
      allowed_prompts: null,
      allowed_collections: null,
      allowed_roles: null,
      redact_document_text: true,
      max_chunk_chars: null,
      max_request_bytes: null,
      max_response_bytes: null,
      updated_by_user_id: null,
      updated_at: "",
    });
    await mcp.updateMCPPolicy({ enabled: true } as never);
    expect(last()).toEqual([
      "/admin/mcp/policy",
      { method: "PATCH", json: { enabled: true }, retry: false },
    ]);
  });

  it("normalizes status payloads", async () => {
    apiRequest.mockResolvedValue({
      feature_enabled: true,
      auth_required: true,
      transport: "http",
      server_name: "srv",
      rate_limit_enabled: false,
      rate_limit_requests: 7,
      rate_limit_window_seconds: 9,
      http_host: "h",
      http_port: 1234,
      http_path: "/x",
      dependencies: { db: { ok: true, detail: "fine" }, q: null, r: { ok: 1 } },
      failed_dependencies: ["q", 2],
    });
    expect(await mcp.getMCPStatus()).toEqual({
      feature_enabled: true,
      auth_required: true,
      transport: "http",
      server_name: "srv",
      rate_limit_enabled: false,
      rate_limit_requests: 7,
      rate_limit_window_seconds: 9,
      http_host: "h",
      http_port: 1234,
      http_path: "/x",
      dependencies: {
        db: { ok: true, detail: "fine" },
        q: { ok: false, detail: null },
        r: { ok: false, detail: null },
      },
      failed_dependencies: ["q"],
    });
    expect(last()[0]).toBe("/admin/mcp/status");
    apiRequest.mockResolvedValue(undefined);
    expect(await mcp.getMCPStatus()).toEqual({
      feature_enabled: false,
      auth_required: false,
      transport: "",
      server_name: "",
      rate_limit_enabled: true,
      rate_limit_requests: 30,
      rate_limit_window_seconds: 60,
      http_host: "",
      http_port: 8010,
      http_path: "/mcp",
      dependencies: {},
      failed_dependencies: [],
    });
  });

  it("normalizes tools and audit events", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          name: "n",
          public_name: "p",
          description: "d",
          capability: "c",
          deprecated_alias: true,
        },
        null,
      ],
      total: 4,
    });
    const tools = await mcp.listMCPTools();
    expect(tools.total).toBe(4);
    expect(tools.items).toEqual([
      {
        name: "n",
        public_name: "p",
        description: "d",
        capability: "c",
        deprecated_alias: true,
      },
      {
        name: "",
        public_name: "",
        description: "",
        capability: "",
        deprecated_alias: false,
      },
    ]);
    apiRequest.mockResolvedValue("x");
    expect(await mcp.listMCPTools()).toEqual({ items: [], total: 0 });
    apiRequest.mockResolvedValue({ items: [{}] });
    expect((await mcp.listMCPTools()).total).toBe(1);

    apiRequest.mockResolvedValue({
      items: [
        {
          id: "e",
          action: "a",
          user_id: "u",
          resource_type: "t",
          resource_id: "r",
          metadata: { k: 1 },
          created_at: "c",
        },
        null,
      ],
      total: 8,
    });
    const events = await mcp.listMCPAuditEvents({ limit: 5, offset: 0 });
    expect(last()[0]).toBe("/admin/mcp/audit-events?limit=5&offset=0");
    expect(events.total).toBe(8);
    expect(events.items).toEqual([
      {
        id: "e",
        action: "a",
        user_id: "u",
        resource_type: "t",
        resource_id: "r",
        metadata: { k: 1 },
        created_at: "c",
      },
      {
        id: "",
        action: "",
        user_id: null,
        resource_type: null,
        resource_id: null,
        metadata: {},
        created_at: "",
      },
    ]);
    apiRequest.mockResolvedValue(null);
    expect(await mcp.listMCPAuditEvents()).toEqual({ items: [], total: 0 });
    expect(last()[0]).toBe("/admin/mcp/audit-events");
    apiRequest.mockResolvedValue({ items: [{}] });
    expect((await mcp.listMCPAuditEvents()).total).toBe(1);
  });
});

describe("metadata, model, notification and onboarding clients", () => {
  it("covers metadata filters and audit", async () => {
    await metadata.filterDocumentsByMetadata([
      { fieldId: "f1", value: "v1" },
      { fieldId: "f2", value: "v2" },
    ]);
    expect(last()).toEqual([
      "/admin/metadata/filter-documents",
      { query: { filter: ["f1:v1", "f2:v2"] } },
    ]);
    await metadata.getDocumentMetadataAudit("d/1", { limit: 2, offset: 4 });
    expect(last()).toEqual([
      "/documents/d%2F1/metadata/audit",
      { query: { limit: 2, offset: 4 } },
    ]);
    await metadata.getDocumentMetadataAudit("d/1");
    expect(last()[1]).toEqual({
      query: { limit: undefined, offset: undefined },
    });
  });

  it("covers model profiles", async () => {
    await modelProfiles.getEffectiveModelPolicy();
    expect(last()[0]).toBe("/model-profiles/effective");
    await modelProfiles.getModelProfile("chat" as never);
    expect(last()[0]).toBe("/model-profiles/chat");
    await modelProfiles.upsertModelProfile("chat" as never, { m: 1 } as never);
    expect(last()).toEqual([
      "/model-profiles/chat",
      {
        method: "PUT",
        body: JSON.stringify({ m: 1 }),
        headers: { "Content-Type": "application/json" },
      },
    ]);
    await modelProfiles.deleteModelProfile("chat" as never, "why now");
    expect(last()).toEqual([
      "/model-profiles/chat?change_note=why%20now",
      { method: "DELETE" },
    ]);
    await modelProfiles.deleteModelProfile("chat" as never);
    expect(last()[0]).toBe("/model-profiles/chat");
    await modelProfiles.validateModelProfile({ m: 2 } as never);
    expect(last()).toEqual([
      "/model-profiles/validate",
      {
        method: "POST",
        body: JSON.stringify({ m: 2 }),
        headers: { "Content-Type": "application/json" },
      },
    ]);
  });

  it("covers model provider diagnostics and settings", async () => {
    await diagnostics.getModelProviderDiagnostics();
    expect(last()[0]).toBe("/admin/model-providers");
    await diagnostics.testModelProviderConnection({ p: 1 } as never);
    expect(last()).toEqual([
      "/admin/model-providers/test",
      {
        method: "POST",
        body: JSON.stringify({ p: 1 }),
        headers: { "Content-Type": "application/json" },
      },
    ]);
    await providerSettings.getModelProviderSettings();
    expect(last()[0]).toBe("/model-provider-settings");
    await providerSettings.updateModelProviderSettings({ s: 1 } as never);
    expect(last()).toEqual([
      "/model-provider-settings",
      { method: "PATCH", json: { s: 1 } },
    ]);
    await providerSettings.resetModelProviderSettings("note");
    expect(last()).toEqual([
      "/model-provider-settings",
      { method: "DELETE", query: { change_note: "note" } },
    ]);
    await providerSettings.resetModelProviderSettings();
    expect(last()[1]).toEqual({ method: "DELETE", query: undefined });
    await providerSettings.getEffectiveModelProviderPolicy();
    expect(last()[0]).toBe("/model-provider-settings/effective-policy");
    await providerSettings.listModelProviderChangeLog({ limit: 1, offset: 2 });
    expect(last()).toEqual([
      "/model-provider-settings/change-log",
      { query: { limit: 1, offset: 2 } },
    ]);
    await providerSettings.listModelProviderChangeLog();
    expect(last()[1]).toEqual({
      query: { limit: undefined, offset: undefined },
    });
  });

  it("covers notification center", async () => {
    await notifications.listNotifications({ limit: 0, offset: 5 });
    expect(last()).toEqual([
      "/notifications",
      { query: { limit: "0", offset: "5" } },
    ]);
    await notifications.listNotifications();
    expect(last()[1]).toEqual({ query: {} });
    await notifications.getUnreadCount();
    expect(last()[0]).toBe("/notifications/unread-count");
    await notifications.markNotificationRead("n1");
    expect(last()).toEqual(["/notifications/n1/read", { method: "PATCH" }]);
    await notifications.markNotificationUnread("n1");
    expect(last()).toEqual(["/notifications/n1/unread", { method: "PATCH" }]);
    await notifications.markAllNotificationsRead();
    expect(last()).toEqual([
      "/notifications/mark-all-read",
      { method: "POST" },
    ]);
  });

  it("covers onboarding", async () => {
    await onboarding.getOnboardingConfig();
    expect(last()).toEqual(["/admin/onboarding/config", { method: "GET" }]);
    await onboarding.patchOnboardingConfig({ sample_docs_enabled: true });
    expect(last()).toEqual([
      "/admin/onboarding/config",
      {
        method: "PATCH",
        body: JSON.stringify({ sample_docs_enabled: true }),
      },
    ]);
    await onboarding.resetOnboarding();
    expect(last()).toEqual(["/admin/onboarding/reset", { method: "POST" }]);
    await onboarding.loadSampleDataset();
    expect(last()).toEqual(["/documents/sample", { method: "POST" }]);
  });

  it("builds org-memory workflow listing queries", async () => {
    await orgMemory.adminListWorkflows({
      status: "active" as never,
      workflow_type: "kb" as never,
      query: "x y",
      limit: 0,
      offset: 3,
    });
    expect(last()[0]).toBe(
      "/admin/memory/workflows?status=active&workflow_type=kb&query=x+y&limit=0&offset=3",
    );
    await orgMemory.adminListWorkflows();
    expect(last()[0]).toBe("/admin/memory/workflows");
    await orgMemory.adminArchiveWorkflow("w1");
    expect(last()).toEqual([
      "/admin/memory/workflows/w1/archive",
      { method: "POST" },
    ]);
  });
});
