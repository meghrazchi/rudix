import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/lib/api/request", () => ({
  apiRequest: (...args: unknown[]) => apiRequest(...args),
}));

import * as agent from "@/lib/api/agent";
import * as sync from "@/lib/api/connector-sync";
import * as metadata from "@/lib/api/metadata";
import * as analytics from "@/lib/api/query-analytics";
import * as ragProfiles from "@/lib/api/rag-profiles";
import * as verified from "@/lib/api/verified-answers";

function lastCall(): [string, Record<string, unknown> | undefined] {
  return apiRequest.mock.calls.at(-1) as [
    string,
    Record<string, unknown> | undefined,
  ];
}

beforeEach(() => {
  apiRequest.mockReset();
  apiRequest.mockResolvedValue({ ok: true });
});

describe("agent client", () => {
  it("maps list filters to status_filter query params", async () => {
    await agent.listAgentApprovals();
    expect(lastCall()[0]).toBe("/agent/approvals");
    await agent.listAgentApprovals({ limit: 5, offset: 0, status: "pending" });
    expect(lastCall()[0]).toBe(
      "/agent/approvals?limit=5&offset=0&status_filter=pending",
    );
    await agent.listAgentRuns({ status: "running" });
    expect(lastCall()[0]).toBe("/agent/runs?status_filter=running");
    await agent.listAgentRuns();
    expect(lastCall()[0]).toBe("/agent/runs");
  });

  it("uses safe auth retry for mutating run calls", async () => {
    await agent.cancelAgentRun("r/1");
    expect(lastCall()).toEqual([
      "/agent/runs/r%2F1/cancel",
      { method: "POST", authRetry: "safe" },
    ]);
    await agent.createAgentRun({ goal: "g" } as never);
    expect(lastCall()[1]).toEqual({
      method: "POST",
      json: { goal: "g" },
      authRetry: "safe",
    });
    await agent.getAgentRun("r1");
    expect(lastCall()[0]).toBe("/agent/runs/r1");
    await agent.decideAgentRunApproval("r1", "a/1", {
      decision: "approved",
    } as never);
    expect(lastCall()[0]).toBe("/agent/runs/r1/approvals/a%2F1/decision");
    expect(lastCall()[1]?.authRetry).toBe("safe");
    await agent.createAgentRunApproval("r1", { reason: "x" } as never);
    expect(lastCall()[0]).toBe("/agent/runs/r1/approvals");
  });
});

describe("connector sync client", () => {
  it("covers job and run endpoints", async () => {
    await sync.createSyncJob("c1", { schedule: "daily" } as never);
    expect(lastCall()).toEqual([
      "/connectors/c1/sync-jobs",
      { method: "POST", json: { schedule: "daily" } },
    ]);
    await sync.listSyncJobs("c1");
    expect(lastCall()[0]).toBe("/connectors/c1/sync-jobs");
    await sync.getSyncJob("c1", "j1");
    expect(lastCall()[0]).toBe("/connectors/c1/sync-jobs/j1");
    await sync.updateSyncJobStatus("c1", "j1", "paused" as never);
    expect(lastCall()[1]).toEqual({
      method: "PATCH",
      json: { status: "paused" },
    });
    await sync.triggerSyncNow("c1");
    expect(lastCall()[0]).toBe("/connectors/c1/sync/now");
    await sync.triggerSyncNow("c1", "j 1");
    expect(lastCall()[0]).toBe("/connectors/c1/sync/now?job_id=j%201");
    await sync.retrySyncRun("r1");
    expect(lastCall()[0]).toBe("/connectors/sync-runs/r1/retry");
    await sync.listSyncRuns("c1");
    expect(lastCall()[0]).toBe("/connectors/c1/sync-runs?limit=20");
    await sync.listSyncRuns("c1", 5);
    expect(lastCall()[0]).toBe("/connectors/c1/sync-runs?limit=5");
    await sync.getSyncRun("r1");
    expect(lastCall()[0]).toBe("/connectors/sync-runs/r1");
    await sync.cancelSyncRun("r1");
    expect(lastCall()).toEqual([
      "/connectors/sync-runs/r1/cancel",
      { method: "POST" },
    ]);
  });
});

describe("verified answers client", () => {
  it("passes filters as query options", async () => {
    await verified.listVerifiedAnswers({
      status: "approved" as never,
      limit: 3,
    });
    expect(lastCall()[0]).toBe("/verified-answers");
    expect(lastCall()[1]?.query).toMatchObject({
      status: "approved",
      limit: 3,
      offset: undefined,
    });
    await verified.listVerifiedAnswers();
    expect(lastCall()[1]?.query).toMatchObject({ status: undefined });
  });

  it("covers CRUD and workflow transitions", async () => {
    await verified.getVerifiedAnswer("v/1");
    expect(lastCall()[0]).toBe("/verified-answers/v%2F1");
    await verified.createVerifiedAnswer({ question: "q" } as never);
    expect(lastCall()[1]).toEqual({ method: "POST", json: { question: "q" } });
    await verified.updateVerifiedAnswer("v1", { answer: "a" } as never);
    expect(lastCall()[1]?.method).toBe("PATCH");
    await verified.archiveVerifiedAnswer("v1");
    expect(lastCall()[1]).toEqual({ method: "DELETE" });
    await verified.submitForReview("v1");
    expect(lastCall()[0]).toBe("/verified-answers/v1/submit-for-review");
    await verified.approveVerifiedAnswer("v1");
    expect(lastCall()[1]?.json).toEqual({ note: null });
    await verified.approveVerifiedAnswer("v1", "ok");
    expect(lastCall()[1]?.json).toEqual({ note: "ok" });
    await verified.rejectVerifiedAnswer("v1", "no");
    expect(lastCall()).toEqual([
      "/verified-answers/v1/reject",
      { method: "POST", json: { note: "no" } },
    ]);
  });
});

describe("query analytics client", () => {
  it("covers summary, trends and gaps", async () => {
    await analytics.getQueryAnalyticsSummary({ from: "a" } as never);
    expect(lastCall()).toEqual([
      "/admin/query-analytics/summary",
      { query: { from: "a" } },
    ]);
    await analytics.getQueryAnalyticsTrends();
    expect(lastCall()).toEqual([
      "/admin/query-analytics/trends",
      { query: {} },
    ]);
    await analytics.listKnowledgeGaps({ status: "open" as never, limit: 2 });
    expect(lastCall()[0]).toBe("/admin/query-analytics/gaps");
    await analytics.createKnowledgeGap({ title: "t" } as never);
    expect(lastCall()[1]?.method).toBe("POST");
    await analytics.updateKnowledgeGap("g/1", {} as never);
    expect(lastCall()[0]).toBe("/admin/query-analytics/gaps/g%2F1");
    await analytics.convertKnowledgeGap("g1", {} as never);
    expect(lastCall()[0]).toBe("/admin/query-analytics/gaps/g1/convert");
    await analytics.detectKnowledgeGaps();
    expect(lastCall()).toEqual([
      "/admin/query-analytics/gaps/detect",
      { method: "POST", json: {} },
    ]);
  });
});

describe("metadata client", () => {
  it("covers field and document metadata endpoints", async () => {
    await metadata.listMetadataFields();
    expect(lastCall()[1]).toEqual({ query: { include_inactive: false } });
    await metadata.createMetadataField({ key: "k" } as never);
    expect(lastCall()[1]?.method).toBe("POST");
    await metadata.getMetadataField("f/1");
    expect(lastCall()[0]).toBe("/admin/metadata/fields/f%2F1");
    await metadata.updateMetadataField("f1", {} as never);
    expect(lastCall()[1]?.method).toBe("PATCH");
    await metadata.deleteMetadataField("f1");
    expect(lastCall()[1]).toEqual({ method: "DELETE" });
    await metadata.suggestTagValues("f1", "pre");
    expect(lastCall()).toEqual([
      "/admin/metadata/fields/f1/suggest",
      { query: { prefix: "pre" } },
    ]);
    await metadata.getDocumentMetadata("d1");
    expect(lastCall()[0]).toBe("/documents/d1/metadata");
    await metadata.setDocumentMetadata("d1", {} as never);
    expect(lastCall()[1]?.method).toBe("PUT");
    await metadata.bulkSetMetadata({} as never);
    expect(lastCall()[0]).toBe("/admin/metadata/bulk-set");
  });
});

describe("rag profiles client", () => {
  it("covers profile endpoints", async () => {
    await ragProfiles.listRagProfiles({ include_archived: true, limit: 1 });
    expect(lastCall()).toEqual([
      "/rag-profiles",
      {
        query: { include_archived: true, limit: 1, offset: undefined },
      },
    ]);
    await ragProfiles.createRagProfile({ name: "n" } as never);
    expect(lastCall()[1]?.method).toBe("POST");
    await ragProfiles.getRagProfile("p/1");
    expect(lastCall()[0]).toBe("/rag-profiles/p%2F1");
    await ragProfiles.updateRagProfile("p1", {} as never);
    expect(lastCall()[1]?.method).toBe("PATCH");
    await ragProfiles.archiveRagProfile("p1");
    expect(lastCall()[0]).toBe("/rag-profiles/p1/archive");
    await ragProfiles.unarchiveRagProfile("p1");
    expect(lastCall()[0]).toBe("/rag-profiles/p1/unarchive");
    await ragProfiles.setDefaultRagProfile("p1");
    expect(lastCall()[0]).toBe("/rag-profiles/p1/set-default");
    await ragProfiles.listRagProfileVersions("p1");
    expect(lastCall()[0]).toBe("/rag-profiles/p1/versions");
  });
});
