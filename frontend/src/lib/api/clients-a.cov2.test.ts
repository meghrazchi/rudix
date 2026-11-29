import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/lib/api/request", () => ({
  apiRequest: (...args: unknown[]) => apiRequest(...args),
}));

import * as ab from "@/lib/api/ab-testing";
import * as agentPolicy from "@/lib/api/admin-agent-policy";
import * as adminEmail from "@/lib/api/admin-email";
import * as governance from "@/lib/api/admin-governance";
import * as usage from "@/lib/api/admin-usage";
import * as agent from "@/lib/api/agent";
import * as analytics from "@/lib/api/analytics";
import * as quality from "@/lib/api/answer-quality";
import * as answerShares from "@/lib/api/answer-shares";
import * as auth from "@/lib/api/auth";
import * as chat from "@/lib/api/chat";

type Call = [string, Record<string, unknown> | undefined];
function last(): Call {
  return apiRequest.mock.calls.at(-1) as Call;
}

beforeEach(() => {
  apiRequest.mockReset();
  apiRequest.mockResolvedValue({ ok: true });
});

describe("ab-testing client", () => {
  it("lists experiments with and without paging", async () => {
    await ab.listAbExperiments({ limit: 5, offset: 10 });
    expect(last()[0]).toBe("/ab-experiments?limit=5&offset=10");
    await ab.listAbExperiments();
    expect(last()[0]).toBe("/ab-experiments?");
  });

  it("creates, reads, updates and deletes experiments", async () => {
    await ab.createAbExperiment({ name: "x" } as never);
    expect(last()).toEqual([
      "/ab-experiments",
      { method: "POST", body: JSON.stringify({ name: "x" }) },
    ]);
    await ab.getAbExperiment("e1");
    expect(last()[0]).toBe("/ab-experiments/e1");
    await ab.updateAbExperiment("e1", { name: "y" } as never);
    expect(last()).toEqual([
      "/ab-experiments/e1",
      { method: "PATCH", body: JSON.stringify({ name: "y" }) },
    ]);
    apiRequest.mockResolvedValue("ignored");
    expect(await ab.deleteAbExperiment("e1")).toBeUndefined();
    expect(last()).toEqual(["/ab-experiments/e1", { method: "DELETE" }]);
  });

  it("manages variants", async () => {
    await ab.addVariant("e1", { label: "A" } as never);
    expect(last()).toEqual([
      "/ab-experiments/e1/variants",
      { method: "POST", body: JSON.stringify({ label: "A" }) },
    ]);
    expect(await ab.removeVariant("e1", "v1")).toBeUndefined();
    expect(last()).toEqual([
      "/ab-experiments/e1/variants/v1",
      { method: "DELETE" },
    ]);
    await ab.approveVariant("e1", "v1", { note: "ok" } as never);
    expect(last()).toEqual([
      "/ab-experiments/e1/variants/v1/approve",
      { method: "POST", body: JSON.stringify({ note: "ok" }) },
    ]);
    await ab.approveVariant("e1", "v1");
    expect(last()[1]?.body).toBe("{}");
    await ab.rejectVariant("e1", "v1", { reason: "no" } as never);
    expect(last()).toEqual([
      "/ab-experiments/e1/variants/v1/reject",
      { method: "POST", body: JSON.stringify({ reason: "no" }) },
    ]);
    await ab.rejectVariant("e1", "v1");
    expect(last()[1]?.body).toBe("{}");
  });

  it("starts, lists, reads and finalizes runs", async () => {
    await ab.startExperimentRun("e1", { dataset: "d" } as never);
    expect(last()).toEqual([
      "/ab-experiments/e1/runs",
      { method: "POST", body: JSON.stringify({ dataset: "d" }) },
    ]);
    await ab.startExperimentRun("e1");
    expect(last()[1]?.body).toBe("{}");
    await ab.listExperimentRuns("e1", { limit: 2, offset: 4 });
    expect(last()[0]).toBe("/ab-experiments/e1/runs?limit=2&offset=4");
    await ab.listExperimentRuns("e1");
    expect(last()[0]).toBe("/ab-experiments/e1/runs?");
    await ab.getExperimentRun("e1", "r1");
    expect(last()[0]).toBe("/ab-experiments/e1/runs/r1");
    await ab.finalizeExperimentRun("e1", "r1");
    expect(last()).toEqual([
      "/ab-experiments/e1/runs/r1/finalize",
      { method: "POST", body: "{}" },
    ]);
  });
});

describe("admin agent policy / governance clients", () => {
  it("gets, upserts and deletes tool policies with encoded names", async () => {
    await agentPolicy.getAgentPolicy();
    expect(last()[0]).toBe("/admin/agent-policy");
    await agentPolicy.upsertToolPolicy("a/b", { enabled: true } as never);
    expect(last()).toEqual([
      "/admin/agent-policy/tools/a%2Fb",
      { method: "PUT", json: { enabled: true } },
    ]);
    expect(await agentPolicy.deleteToolPolicy("a/b")).toBeUndefined();
    expect(last()).toEqual([
      "/admin/agent-policy/tools/a%2Fb",
      { method: "DELETE" },
    ]);
  });

  it("gets and patches the governance policy", async () => {
    await governance.getGovernancePolicy();
    expect(last()[0]).toBe("/admin/governance");
    await governance.updateGovernancePolicy({ x: 1 } as never);
    expect(last()).toEqual([
      "/admin/governance",
      { method: "PATCH", json: { x: 1 } },
    ]);
  });

  it("exposes safe provider-security defaults", () => {
    expect(governance.DEFAULT_PROVIDER_SECURITY).toEqual({
      local_only_mode: false,
      cloud_fallback_allowed: true,
      allowed_provider_profiles: [],
      admin_only_model_selection: true,
      retention_warning_acknowledged: false,
    });
  });
});

describe("admin email delivery logs", () => {
  it("normalises dates and drops blank filters", async () => {
    await adminEmail.listEmailDeliveryLogs({
      limit: 10,
      offset: 0,
      status: "sent",
      event_type: "invite",
      recipient: "  a@b.c ",
      from: "2026-01-02T03:04:05Z",
      to: "not-a-date",
    } as never);
    expect(last()[0]).toBe("/admin/email/delivery-logs");
    expect(last()[1]).toEqual({
      query: {
        limit: 10,
        offset: 0,
        status: "sent",
        event_type: "invite",
        recipient: "a@b.c",
        from: "2026-01-02T03:04:05.000Z",
        to: undefined,
      },
    });
    await adminEmail.listEmailDeliveryLogs({
      limit: 1,
      offset: 1,
      status: "",
      from: "",
    } as never);
    expect(last()[1]).toEqual({
      query: {
        limit: 1,
        offset: 1,
        status: undefined,
        event_type: undefined,
        recipient: undefined,
        from: undefined,
        to: undefined,
      },
    });
  });
});

describe("admin usage exports", () => {
  it("requests audit-log and usage exports as blobs with the format", async () => {
    await usage.exportAuditLogs("csv" as never, { limit: 3 } as never);
    expect(last()).toEqual([
      "/admin/audit-logs/export",
      { query: { limit: 3, format: "csv" }, responseType: "blob" },
    ]);
    await usage.exportAuditLogs("json" as never);
    expect(last()[1]?.query).toEqual({ format: "json" });
    await usage.exportUsageDashboard("csv" as never, { days: 7 } as never);
    expect(last()).toEqual([
      "/admin/usage/export",
      { query: { days: 7, format: "csv" }, responseType: "blob" },
    ]);
    await usage.exportUsageDashboard("json" as never);
    expect(last()[1]?.query).toEqual({ format: "json" });
  });
});

describe("agent client", () => {
  it("lists runs with filters", async () => {
    await agent.listAgentRuns({ limit: 5, offset: 2, status: "done" });
    expect(last()[0]).toBe("/agent/runs?limit=5&offset=2&status_filter=done");
    await agent.listAgentRuns();
    expect(last()[0]).toBe("/agent/runs");
  });

  it("comments on approvals", async () => {
    await agent.commentAgentRunApproval("r/1", "a/1", "hi");
    expect(last()).toEqual([
      "/agent/runs/r%2F1/approvals/a%2F1/comment",
      { method: "POST", json: { comment: "hi" }, authRetry: "safe" },
    ]);
  });

  it("handles trace replay endpoints", async () => {
    await agent.getAgentRunTrace("r/1");
    expect(last()[0]).toBe("/agent/runs/r%2F1/trace");
    await agent.exportAgentRunTrace("r/1");
    expect(last()[0]).toBe("/agent/runs/r%2F1/trace/export");
    await agent.shareAgentRunTrace("r/1", { ttl: 1 } as never);
    expect(last()).toEqual([
      "/agent/runs/r%2F1/trace/share",
      { method: "POST", json: { ttl: 1 }, authRetry: "safe" },
    ]);
    await agent.getSharedAgentTrace("t/k");
    expect(last()[0]).toBe("/agent/traces/shared/t%2Fk");
    await agent.getTraceRetentionPolicy();
    expect(last()[0]).toBe("/admin/agent/trace-retention");
    await agent.updateTraceRetentionPolicy({ days: 3 } as never);
    expect(last()).toEqual([
      "/admin/agent/trace-retention",
      { method: "PATCH", json: { days: 3 }, authRetry: "safe" },
    ]);
  });
});

describe("analytics / answer quality / answer shares", () => {
  it("passes analytics query through", async () => {
    await analytics.getAnalyticsSummary({ from: "a" });
    expect(last()).toEqual(["/analytics/summary", { query: { from: "a" } }]);
    await analytics.getAnalyticsSummary();
    expect(last()[1]).toEqual({ query: {} });
  });

  it("builds the answer quality query string", async () => {
    await quality.getAnswerQualityReport({
      limit: 5,
      direction: "asc",
      sort: undefined,
    } as never);
    expect(last()[0]).toBe("/reports/answer-quality?limit=5&direction=asc");
    await quality.getAnswerQualityReport();
    expect(last()[0]).toBe("/reports/answer-quality");
    await quality.getAnswerQualityDetail("m/1");
    expect(last()[0]).toBe("/reports/answer-quality/m%2F1");
  });

  it("lists, revokes and reads shares", async () => {
    await answerShares.listAnswerShares("m/1");
    expect(last()[0]).toBe("/chat/messages/m%2F1/shares");
    await answerShares.revokeAnswerShare("m/1", "s/1");
    expect(last()).toEqual([
      "/chat/messages/m%2F1/shares/s%2F1",
      { method: "DELETE" },
    ]);
    await answerShares.getSharedAnswer("tok", "p w");
    expect(last()[0]).toBe("/chat/answer-shared/tok?password=p%20w");
    await answerShares.getSharedAnswer("tok");
    expect(last()[0]).toBe("/chat/answer-shared/tok");
  });
});

describe("auth + chat session clients", () => {
  it("normalises effective permissions", async () => {
    apiRequest.mockResolvedValue({
      permissions: ["a", 2],
      role: "admin",
      custom_role_id: "c1",
    });
    expect(await auth.fetchEffectivePermissions()).toEqual({
      permissions: ["a"],
      role: "admin",
      custom_role_id: "c1",
    });
    expect(last()).toEqual([
      "/auth/effective-permissions",
      { method: "GET", retry: false },
    ]);
    apiRequest.mockResolvedValue({ permissions: "x", role: 3 });
    expect(await auth.fetchEffectivePermissions()).toEqual({
      permissions: [],
      role: "",
      custom_role_id: null,
    });
    apiRequest.mockResolvedValue(null);
    expect((await auth.fetchEffectivePermissions()).role).toBe("");
  });

  it("gets, patches and deletes chat sessions", async () => {
    await chat.getChatSession("s/1");
    expect(last()[0]).toBe("/chat/sessions/s%2F1");
    await chat.updateChatSession("s/1", { title: "t" } as never);
    expect(last()).toEqual([
      "/chat/sessions/s%2F1",
      { method: "PATCH", json: { title: "t" } },
    ]);
    await chat.deleteChatSession("s/1");
    expect(last()).toEqual(["/chat/sessions/s%2F1", { method: "DELETE" }]);
  });
});
