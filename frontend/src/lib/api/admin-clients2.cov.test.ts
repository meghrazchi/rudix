import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/lib/api/request", () => ({
  apiRequest: (...args: unknown[]) => apiRequest(...args),
}));

import * as policy from "@/lib/api/ai-response-policy";
import * as debuggerApi from "@/lib/api/access-debugger";
import * as roles from "@/lib/api/roles";
import * as failedJobs from "@/lib/api/failed-jobs";
import * as apiKeys from "@/lib/api/api-keys";
import * as memory from "@/lib/api/org-memory";

function lastCall(): [string, Record<string, unknown> | undefined] {
  return apiRequest.mock.calls.at(-1) as [
    string,
    Record<string, unknown> | undefined,
  ];
}

beforeEach(() => {
  apiRequest.mockReset();
  apiRequest.mockResolvedValue({});
});

describe("ai response policy client", () => {
  it("lists with pagination and returns the payload", async () => {
    apiRequest.mockResolvedValue({ items: [], total: 0 });
    expect(await policy.listAiResponsePolicies()).toEqual({
      items: [],
      total: 0,
    });
    expect(lastCall()[0]).toBe("/admin/ai-response-policy");
    await policy.listAiResponsePolicies({ limit: 10, offset: 0 });
    expect(lastCall()[0]).toBe("/admin/ai-response-policy?limit=10&offset=0");
  });

  it("covers CRUD and activation endpoints", async () => {
    await policy.getActiveAiResponsePolicy();
    expect(lastCall()[0]).toBe("/admin/ai-response-policy/active");
    await policy.getAiResponsePolicy("p/1");
    expect(lastCall()[0]).toBe("/admin/ai-response-policy/p%2F1");
    await policy.createAiResponsePolicy({ name: "x" } as never);
    expect(lastCall()[1]).toEqual({ method: "POST", json: { name: "x" } });
    await policy.updateAiResponsePolicy("p1", { name: "y" } as never);
    expect(lastCall()[1]).toEqual({ method: "PATCH", json: { name: "y" } });
    await policy.deleteAiResponsePolicy("p1");
    expect(lastCall()[1]).toEqual({ method: "DELETE" });
    await policy.activateAiResponsePolicy("p1");
    expect(lastCall()).toEqual([
      "/admin/ai-response-policy/p1/activate",
      { method: "POST" },
    ]);
    await policy.deactivateAiResponsePolicy("p1");
    expect(lastCall()[0]).toBe("/admin/ai-response-policy/p1/deactivate");
  });

  it("covers collection overrides, preview and logs", async () => {
    await policy.upsertCollectionPolicyOverride("p1", "c/1", {} as never);
    expect(lastCall()[0]).toBe(
      "/admin/ai-response-policy/p1/collections/c%2F1",
    );
    expect(lastCall()[1]?.method).toBe("PUT");
    await policy.deleteCollectionPolicyOverride("p1", "c1");
    expect(lastCall()[1]).toEqual({ method: "DELETE" });
    await policy.previewAiResponsePolicy({ question: "q" } as never);
    expect(lastCall()[0]).toBe("/admin/ai-response-policy/preview");
    await policy.listPolicyEvaluationLogs();
    expect(lastCall()[0]).toBe("/admin/ai-response-policy/logs");
    await policy.listPolicyEvaluationLogs({
      outcome: "blocked" as never,
      limit: 5,
      offset: 10,
    });
    expect(lastCall()[0]).toBe(
      "/admin/ai-response-policy/logs?outcome=blocked&limit=5&offset=10",
    );
  });
});

describe("access debugger client", () => {
  it("searchOrgUsers builds the query", async () => {
    apiRequest.mockResolvedValue({ items: [] });
    await debuggerApi.searchOrgUsers({ q: "ann", limit: 5 });
    expect(lastCall()[0]).toBe("/admin/access-debugger/users?q=ann&limit=5");
    const out = await debuggerApi.searchOrgUsers();
    expect(lastCall()[0]).toBe("/admin/access-debugger/users");
    expect(out.items).toEqual([]);
  });

  it("simulateAccess posts the request", async () => {
    const req = { user_id: "u", resource_type: "document", action: "read" };
    await debuggerApi.simulateAccess(req as never);
    expect(lastCall()).toEqual([
      "/admin/access-debugger/simulate",
      { method: "POST", json: req, retry: false },
    ]);
  });
});

describe("roles client", () => {
  it("lists permissions and roles with safe defaults", async () => {
    apiRequest.mockResolvedValue({ items: [{ key: "k" }] });
    expect((await roles.listPermissions()).items).toHaveLength(1);
    expect(lastCall()[0]).toBe("/admin/roles/permissions");
    apiRequest.mockResolvedValue(null);
    const r = await roles.listRoles();
    expect(lastCall()[0]).toBe("/admin/roles");
    expect(r.builtin_roles).toEqual([]);
    expect(r.custom_roles).toEqual([]);
  });

  it("manages custom roles", async () => {
    await roles.getCustomRole("r/1");
    expect(lastCall()[0]).toBe("/admin/roles/r%2F1");
    await roles.createCustomRole({ name: "n", permissions: ["p"] } as never);
    expect(lastCall()[1]?.json).toEqual({
      name: "n",
      description: null,
      base_role: null,
      permissions: ["p"],
    });
    await roles.updateCustomRole("r1", { name: "m" } as never);
    expect(lastCall()[1]?.method).toBe("PATCH");
    await roles.deleteCustomRole("r1");
    expect(lastCall()[1]?.method).toBe("DELETE");
  });
});

describe("failed jobs client", () => {
  it("builds filter queries", async () => {
    await failedJobs.listFailedJobs();
    expect(lastCall()[0]).toBe("/admin/failed-jobs");
    await failedJobs.listFailedJobs({
      job_type: "ingest",
      status: "open",
      queue_name: "q",
      retryable_only: true,
      page: 1,
      page_size: 20,
    } as never);
    expect(lastCall()[0]).toBe(
      "/admin/failed-jobs?job_type=ingest&status=open&queue_name=q&retryable_only=true&page=1&page_size=20",
    );
  });

  it("calls action endpoints", async () => {
    await failedJobs.getFailedJob("j1");
    expect(lastCall()[0]).toBe("/admin/failed-jobs/j1");
    await failedJobs.retryFailedJob("j1");
    expect(lastCall()).toEqual([
      "/admin/failed-jobs/j1/retry",
      { method: "POST" },
    ]);
    await failedJobs.bulkRetryFailedJobs(["a", "b"]);
    expect(lastCall()[1]).toEqual({
      method: "POST",
      json: { job_ids: ["a", "b"] },
    });
    await failedJobs.cancelFailedJob("j1");
    expect(lastCall()[0]).toBe("/admin/failed-jobs/j1/cancel");
    await failedJobs.resolveFailedJob("j1");
    expect(lastCall()[0]).toBe("/admin/failed-jobs/j1/resolve");
  });
});

describe("api keys client", () => {
  it("lists and fetches keys", async () => {
    apiRequest.mockResolvedValue({ items: [{ id: "k1" }] });
    expect((await apiKeys.listApiKeys()).items).toHaveLength(1);
    expect(lastCall()[0]).toBe("/admin/api-keys");
    apiRequest.mockResolvedValue({ id: "k/1" });
    await apiKeys.getApiKey("k/1");
    expect(lastCall()[0]).toBe("/admin/api-keys/k%2F1");
  });

  it("creates with defaults and manages lifecycle", async () => {
    await apiKeys.createApiKey({ name: "n", scopes: ["s"] } as never);
    expect(lastCall()[1]?.json).toEqual({
      name: "n",
      description: null,
      scopes: ["s"],
      expires_at: null,
    });
    await apiKeys.updateApiKey("k1", { name: "m" } as never);
    expect(lastCall()[1]?.method).toBe("PATCH");
    await apiKeys.revokeApiKey("k1");
    expect(lastCall()[1]?.method).toBe("DELETE");
    await apiKeys.rotateApiKey("k1");
    expect(lastCall()[0]).toBe("/admin/api-keys/k1/rotate");
  });
});

describe("org memory client", () => {
  it("lists workflows with filters", async () => {
    await memory.listWorkflows();
    expect(lastCall()[0]).toBe("/memory/workflows");
    await memory.listWorkflows({
      workflow_type: "qa" as never,
      query: "x y",
      limit: 5,
      offset: 0,
    });
    expect(lastCall()[0]).toBe(
      "/memory/workflows?workflow_type=qa&query=x+y&limit=5&offset=0",
    );
    await memory.adminListWorkflows({
      status: "archived" as never,
      limit: 1,
    });
    expect(lastCall()[0]).toBe(
      "/admin/memory/workflows?status=archived&limit=1",
    );
    await memory.adminListWorkflows();
    expect(lastCall()[0]).toBe("/admin/memory/workflows");
  });

  it("serializes workflow bodies as JSON strings", async () => {
    await memory.getWorkflow("w1");
    expect(lastCall()[0]).toBe("/memory/workflows/w1");
    await memory.createWorkflow({ title: "t" } as never);
    expect(lastCall()[1]).toEqual({
      method: "POST",
      body: JSON.stringify({ title: "t" }),
    });
    await memory.updateWorkflow("w1", { title: "u" } as never);
    expect(lastCall()[1]?.method).toBe("PATCH");
    await memory.incrementWorkflowUse("w1");
    expect(lastCall()[0]).toBe("/memory/workflows/w1/increment-use");
    await memory.adminArchiveWorkflow("w1");
    expect(lastCall()[0]).toBe("/admin/memory/workflows/w1/archive");
    await memory.adminDeleteWorkflow("w1");
    expect(lastCall()[1]).toEqual({ method: "DELETE" });
  });

  it("manages preferences", async () => {
    await memory.getMemoryPreferences();
    expect(lastCall()[0]).toBe("/memory/preferences");
    await memory.upsertMemoryPreferences({ a: 1 } as never);
    expect(lastCall()[1]).toEqual({
      method: "PUT",
      body: JSON.stringify({ a: 1 }),
    });
    await memory.deleteMemoryPreferences();
    expect(lastCall()).toEqual(["/memory/preferences", { method: "DELETE" }]);
  });
});
