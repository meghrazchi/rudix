import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/lib/api/request", () => ({
  apiRequest: (...args: unknown[]) => apiRequest(...args),
}));

import * as permissions from "@/lib/api/permissions";
import * as conflicts from "@/lib/api/conflicts";
import * as mcp from "@/lib/api/mcp";
import * as webhooks from "@/lib/api/webhooks";
import * as serviceAccounts from "@/lib/api/service-accounts";
import * as incidents from "@/lib/api/incidents";

function lastCall(): [string, Record<string, unknown>] {
  return apiRequest.mock.calls.at(-1) as [string, Record<string, unknown>];
}

beforeEach(() => {
  apiRequest.mockReset();
});

describe("permissions client", () => {
  it("getRoleMatrix normalizes and filters non-string permissions", async () => {
    apiRequest.mockResolvedValue({
      roles: [
        {
          role: "admin",
          label: "Admin",
          is_builtin: true,
          permissions: ["a", 1, "b"],
          overridden_permissions: ["a", null],
        },
        null,
      ],
      all_permissions: ["a", 5],
    });
    const out = await permissions.getRoleMatrix();
    expect(lastCall()[0]).toBe("/admin/permissions/role-matrix");
    expect(out.all_permissions).toEqual(["a"]);
    expect(out.roles[0]).toMatchObject({
      role: "admin",
      is_builtin: true,
      permissions: ["a", "b"],
      overridden_permissions: ["a"],
      description: "",
    });
    expect(out.roles[1].role).toBe("");
  });

  it("getRoleMatrix tolerates a non-object payload", async () => {
    apiRequest.mockResolvedValue(null);
    expect(await permissions.getRoleMatrix()).toEqual({
      roles: [],
      all_permissions: [],
    });
  });

  it("updateRolePermissions encodes role and falls back to input", async () => {
    apiRequest.mockResolvedValue(undefined);
    const out = await permissions.updateRolePermissions("a/b", ["x"]);
    const [url, opts] = lastCall();
    expect(url).toBe("/admin/permissions/role-matrix/a%2Fb");
    expect(opts).toMatchObject({
      method: "PATCH",
      json: { permissions: ["x"] },
    });
    expect(out).toEqual({
      role: "a/b",
      permissions: ["x"],
      overridden_permissions: [],
    });
  });

  it("updateRolePermissions prefers server values", async () => {
    apiRequest.mockResolvedValue({
      role: "r",
      permissions: ["p"],
      overridden_permissions: ["p"],
    });
    const out = await permissions.updateRolePermissions("r", ["z"]);
    expect(out.permissions).toEqual(["p"]);
    expect(out.overridden_permissions).toEqual(["p"]);
  });

  it("lists grants and denies with query params and defaults", async () => {
    apiRequest.mockResolvedValue({ items: [{ id: "g1", kind: "deny" }] });
    const grants = await permissions.listResourceGrants({
      resource_type: "document",
      status: "active",
      page: 2,
      page_size: 10,
    });
    expect(lastCall()[0]).toBe(
      "/admin/permissions/resource-grants?resource_type=document&status=active&page=2&page_size=10",
    );
    expect(grants).toMatchObject({ total: 0, page: 1, page_size: 50 });
    expect(grants.items[0]).toMatchObject({ id: "g1", kind: "deny" });
    expect(grants.items[0].user_id).toBeNull();

    apiRequest.mockResolvedValue({
      items: [],
      total: 3,
      page: 4,
      page_size: 5,
    });
    const denies = await permissions.listResourceDenies();
    expect(lastCall()[0]).toBe("/admin/permissions/resource-denies");
    expect(denies).toEqual({ items: [], total: 3, page: 4, page_size: 5 });
    await permissions.listResourceDenies({ status: "revoked" });
    expect(lastCall()[0]).toBe(
      "/admin/permissions/resource-denies?status=revoked",
    );
  });

  it("keeps who a rule names and why it has no effect", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          principal_label: "ana@example.com",
          applies: false,
          not_applied_reason: "full_access",
        },
        { not_applied_reason: "something new" },
      ],
    });
    const { items } = await permissions.listResourceDenies();
    expect(items[0]).toMatchObject({
      principal_label: "ana@example.com",
      applies: false,
      not_applied_reason: "full_access",
    });
    expect(items[1]).toMatchObject({ applies: true, not_applied_reason: null });
  });

  it("creates and revokes grants and denies", async () => {
    apiRequest.mockResolvedValue({ id: "n1", kind: "grant" });
    const req = {
      principal_type: "user",
      principal_value: "u1",
      resource_type: "document",
      action: "read",
    };
    const g = await permissions.createResourceGrant(req);
    expect(lastCall()).toEqual([
      "/admin/permissions/resource-grants",
      { method: "POST", json: req, retry: false },
    ]);
    expect(g.id).toBe("n1");
    await permissions.createResourceDeny(req);
    expect(lastCall()[0]).toBe("/admin/permissions/resource-denies");
    await permissions.revokeResourceGrant("g/1");
    expect(lastCall()[0]).toBe("/admin/permissions/resource-grants/g%2F1");
    expect(lastCall()[1].method).toBe("DELETE");
    await permissions.revokeResourceDeny("d1");
    expect(lastCall()[0]).toBe("/admin/permissions/resource-denies/d1");
    expect(lastCall()[1].method).toBe("DELETE");
  });
});

describe("conflicts client", () => {
  it("listConflicts builds the query string", async () => {
    apiRequest.mockResolvedValue({ items: [{ id: "c1" }] });
    const out = await conflicts.listConflicts({
      severity: "high",
      status: "open",
      resource_type: "document",
      page: 3,
      page_size: 20,
    } as never);
    expect(lastCall()[0]).toBe(
      "/admin/permissions/conflicts?severity=high&status=open&resource_type=document&page=3&page_size=20",
    );
    expect(out.items).toHaveLength(1);
    expect(out.items[0].id).toBe("c1");
  });

  it("listConflicts without params uses the bare path", async () => {
    apiRequest.mockResolvedValue({});
    const out = await conflicts.listConflicts();
    expect(lastCall()[0]).toBe("/admin/permissions/conflicts");
    expect(out.items).toEqual([]);
  });

  it("get, update, scan and explain hit the right endpoints", async () => {
    apiRequest.mockResolvedValue({ id: "c/1" });
    await conflicts.getConflict("c/1");
    expect(lastCall()[0]).toBe("/admin/permissions/conflicts/c%2F1");
    await conflicts.updateConflictStatus("c1", { status: "resolved" } as never);
    expect(lastCall()[0]).toBe("/admin/permissions/conflicts/c1/status");
    expect(lastCall()[1]).toMatchObject({
      method: "PATCH",
      json: { status: "resolved" },
    });

    apiRequest.mockResolvedValue({ conflicts_detected: 2, scanned_grants: 4 });
    const scan = await conflicts.scanForConflicts();
    expect(lastCall()[1].method).toBe("POST");
    expect(scan.conflicts_detected).toBe(2);
    expect(scan.scanned_grants).toBe(4);
    expect(scan.scanned_denies).toBe(0);
    expect(scan.scanned_acl_mappings).toBe(0);

    apiRequest.mockResolvedValue({ remediation: ["fix", 3] });
    const exp = await conflicts.explainDecision({
      subject_user_id: "u1",
      resource_type: "document",
      action: "read",
      resource_id: "r1",
    });
    expect(lastCall()[0]).toBe(
      "/admin/permissions/explain-decision?subject_user_id=u1&resource_type=document&action=read&resource_id=r1",
    );
    expect(exp.remediation).toEqual(["fix"]);
    await conflicts.explainDecision({
      subject_user_id: "u1",
      resource_type: "document",
      action: "read",
    });
    expect(lastCall()[0]).not.toContain("resource_id");
  });
});

describe("mcp client", () => {
  it("policy get/update", async () => {
    apiRequest.mockResolvedValue({});
    const p = await mcp.getMCPPolicy();
    expect(lastCall()[0]).toBe("/admin/mcp/policy");
    expect(p).toBeTruthy();
    await mcp.updateMCPPolicy({ enabled: true } as never);
    expect(lastCall()[1]).toMatchObject({
      method: "PATCH",
      json: { enabled: true },
    });
  });

  it("status, tools, audit events", async () => {
    apiRequest.mockResolvedValue({});
    await mcp.getMCPStatus();
    expect(lastCall()[0]).toBe("/admin/mcp/status");
    apiRequest.mockResolvedValue({ items: [{ name: "t" }] });
    const tools = await mcp.listMCPTools();
    expect(lastCall()[0]).toBe("/admin/mcp/tools");
    expect(tools.items).toHaveLength(1);
    const audit = await mcp.listMCPAuditEvents({ limit: 5, offset: 0 });
    expect(lastCall()[0]).toBe("/admin/mcp/audit-events?limit=5&offset=0");
    expect(audit.items).toHaveLength(1);
    apiRequest.mockResolvedValue(null);
    const empty = await mcp.listMCPAuditEvents();
    expect(lastCall()[0]).toBe("/admin/mcp/audit-events");
    expect(empty.items).toEqual([]);
    expect((await mcp.listMCPTools()).items).toEqual([]);
  });
});

describe("webhooks client", () => {
  it("lists, gets, deletes and rotates with encoded ids", async () => {
    apiRequest.mockResolvedValue({ items: [{ id: "w1" }] });
    expect((await webhooks.listWebhooks()).items).toHaveLength(1);
    expect(lastCall()[0]).toBe("/admin/webhooks");
    apiRequest.mockResolvedValue({ id: "w/1" });
    await webhooks.getWebhook("w/1");
    expect(lastCall()[0]).toBe("/admin/webhooks/w%2F1");
    await webhooks.deleteWebhook("w1");
    expect(lastCall()[1].method).toBe("DELETE");
    await webhooks.rotateWebhookSecret("w1");
    expect(lastCall()[0]).toBe("/admin/webhooks/w1/rotate-secret");
    expect(lastCall()[1].method).toBe("POST");
  });

  it("createWebhook applies the default retry policy", async () => {
    apiRequest.mockResolvedValue({});
    await webhooks.createWebhook({
      name: "n",
      url: "https://x.test",
      event_types: ["a"],
    } as never);
    expect(lastCall()[1].json).toEqual({
      name: "n",
      description: null,
      url: "https://x.test",
      event_types: ["a"],
      retry_policy: { max_attempts: 5, backoff_seconds: 60 },
    });
  });

  it("update, test and deliveries", async () => {
    apiRequest.mockResolvedValue({});
    await webhooks.updateWebhook("w1", { name: "z" } as never);
    expect(lastCall()[1]).toMatchObject({
      method: "PATCH",
      json: { name: "z" },
    });
    apiRequest.mockResolvedValue({ items: [{ id: "d1" }] });
    expect((await webhooks.testWebhook("w1")).items).toHaveLength(1);
    expect(lastCall()[0]).toBe("/admin/webhooks/w1/test");
    expect((await webhooks.listWebhookDeliveries("w1")).items).toHaveLength(1);
    expect(lastCall()[0]).toBe("/admin/webhooks/w1/deliveries");
    apiRequest.mockResolvedValue(undefined);
    expect((await webhooks.listWebhookDeliveries("w1")).items).toEqual([]);
  });
});

describe("service accounts client", () => {
  it("manages accounts", async () => {
    apiRequest.mockResolvedValue({ items: [{ id: "a1" }] });
    expect((await serviceAccounts.listServiceAccounts()).items).toHaveLength(1);
    apiRequest.mockResolvedValue({ id: "a1" });
    await serviceAccounts.getServiceAccount("a/1");
    expect(lastCall()[0]).toBe("/admin/service-accounts/a%2F1");
    await serviceAccounts.createServiceAccount({
      name: "n",
      scopes: ["s"],
    } as never);
    expect(lastCall()[1].json).toEqual({
      name: "n",
      description: null,
      environment: "production",
      scopes: ["s"],
    });
    await serviceAccounts.updateServiceAccount("a1", { name: "m" } as never);
    expect(lastCall()[1].method).toBe("PATCH");
    await serviceAccounts.deactivateServiceAccount("a1");
    expect(lastCall()[0]).toBe("/admin/service-accounts/a1/deactivate");
    await serviceAccounts.reactivateServiceAccount("a1");
    expect(lastCall()[0]).toBe("/admin/service-accounts/a1/reactivate");
  });

  it("manages tokens", async () => {
    apiRequest.mockResolvedValue({ items: [{ id: "t1" }] });
    expect((await serviceAccounts.listTokens("a1")).items).toHaveLength(1);
    expect(lastCall()[0]).toBe("/admin/service-accounts/a1/tokens");
    apiRequest.mockResolvedValue({});
    await serviceAccounts.createToken("a1", { name: "tok" });
    expect(lastCall()[1].json).toEqual({ name: "tok", expires_at: null });
    await serviceAccounts.revokeToken("a1", "t/1");
    expect(lastCall()[0]).toBe("/admin/service-accounts/a1/tokens/t%2F1");
    expect(lastCall()[1].method).toBe("DELETE");
    await serviceAccounts.rotateToken("a1", "t1");
    expect(lastCall()[0]).toBe("/admin/service-accounts/a1/tokens/t1/rotate");
  });
});

describe("incidents client", () => {
  it("builds queries and bodies", async () => {
    apiRequest.mockResolvedValue({});
    await incidents.getStatusSnapshot();
    expect(lastCall()[0]).toBe("/admin/status");
    await incidents.getStatusBanner();
    expect(lastCall()[0]).toBe("/status/banner");
    await incidents.listIncidents();
    expect(lastCall()[0]).toBe("/admin/incidents");
    await incidents.listIncidents({
      status: "resolved",
      severity: "high",
      active_only: true,
      page: 0,
      page_size: 5,
    });
    expect(lastCall()[0]).toBe(
      "/admin/incidents?status=resolved&severity=high&active_only=true&page=0&page_size=5",
    );
    await incidents.getIncident("i1");
    expect(lastCall()[0]).toBe("/admin/incidents/i1");
    const incident = {
      title: "t",
      severity: "high" as const,
      is_public: false,
    };
    await incidents.createIncident(incident);
    expect(lastCall()[1]).toEqual({ method: "POST", json: incident });
    await incidents.updateIncident("i1", { status: "resolved" });
    expect(lastCall()[1].method).toBe("PATCH");
    await incidents.addIncidentNote("i1", { note: "n" });
    expect(lastCall()[0]).toBe("/admin/incidents/i1/notes");
  });
});
