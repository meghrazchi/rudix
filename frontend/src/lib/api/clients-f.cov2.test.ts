import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
const apiRequestVoid = vi.fn();
vi.mock("@/lib/api/request", () => ({
  apiRequest: (...args: unknown[]) => apiRequest(...args),
  apiRequestVoid: (...args: unknown[]) => apiRequestVoid(...args),
}));

const env: Record<string, string | undefined> = {};
vi.mock("@/lib/public-env", () => ({
  publicEnv: (key: string, fallback?: string) => env[key] ?? fallback,
}));

const authSession = vi.hoisted(() => ({
  readSessionFromStorage: vi.fn(),
  writeSessionToStorage: vi.fn(),
  clearSessionStorage: vi.fn(),
}));
vi.mock("@/lib/auth-session", () => authSession);

import * as quotas from "@/lib/api/quotas";
import * as ragProfiles from "@/lib/api/rag-profiles";
import * as roles from "@/lib/api/roles";
import * as safety from "@/lib/api/safety-evals";
import * as scim from "@/lib/api/scim";
import * as security from "@/lib/api/security";
import * as serviceAccounts from "@/lib/api/service-accounts";
import * as session from "@/lib/api/session";
import * as shares from "@/lib/api/shares";
import * as sourceHealth from "@/lib/api/source-health";
import * as sso from "@/lib/api/sso";
import * as trust from "@/lib/api/trust_analytics";
import * as verified from "@/lib/api/verified-answers";
import * as webhooks from "@/lib/api/webhooks";
import * as portability from "@/lib/api/workspace-portability";

type Call = [string, Record<string, unknown> | undefined];
function last(): Call {
  return apiRequest.mock.calls.at(-1) as Call;
}

beforeEach(() => {
  apiRequest.mockReset();
  apiRequestVoid.mockReset();
  apiRequest.mockResolvedValue({ ok: true });
  for (const k of Object.keys(env)) delete env[k];
  Object.values(authSession).forEach((f) => f.mockReset());
});

describe("quotas and rag-profiles clients", () => {
  it("covers quota endpoints", async () => {
    await quotas.getQuotaPolicy();
    expect(last()[0]).toBe("/admin/quotas/policy");
    await quotas.updateQuotaPolicy({ limits: {} } as never);
    expect(last()).toEqual([
      "/admin/quotas/policy",
      { method: "PATCH", json: { limits: {} } },
    ]);
    await quotas.resetQuotaPolicy("why");
    expect(last()).toEqual([
      "/admin/quotas/policy",
      { method: "DELETE", query: { change_note: "why" } },
    ]);
    await quotas.resetQuotaPolicy();
    expect(last()[1]).toEqual({ method: "DELETE", query: undefined });
    await quotas.getAdminQuotaUsage();
    expect(last()[0]).toBe("/admin/quotas/usage");
    await quotas.getMyQuotaUsage();
    expect(last()[0]).toBe("/quotas/my-usage");
    await quotas.listQuotaOverrides({ limit: 2, offset: 4 });
    expect(last()).toEqual([
      "/admin/quotas/overrides",
      { query: { limit: 2, offset: 4 } },
    ]);
    await quotas.listQuotaOverrides();
    expect(last()[1]).toEqual({
      query: { limit: undefined, offset: undefined },
    });
    await quotas.createQuotaOverride({ quota: "q" } as never);
    expect(last()).toEqual([
      "/admin/quotas/overrides",
      { method: "POST", json: { quota: "q" } },
    ]);
    await quotas.deleteQuotaOverride("o1");
    expect(last()).toEqual([
      "/admin/quotas/overrides/o1",
      { method: "DELETE" },
    ]);
    await quotas.listQuotaChangeLog({ limit: 1, offset: 0 });
    expect(last()).toEqual([
      "/admin/quotas/change-log",
      { query: { limit: 1, offset: 0 } },
    ]);
    await quotas.listQuotaChangeLog();
    expect(last()[1]).toEqual({
      query: { limit: undefined, offset: undefined },
    });
  });

  it("updates stage limits through the policy patch", async () => {
    await quotas.updateStageLimits({ rerank: false });
    expect(last()).toEqual([
      "/admin/quotas/policy",
      { method: "PATCH", json: { stage_limits: { rerank: false } } },
    ]);
    await quotas.updateStageLimits(null);
    expect((last()[1] as { json: unknown }).json).toEqual({
      stage_limits: null,
    });
  });

  it("covers rag profile endpoints", async () => {
    await ragProfiles.listRagProfileVersions("p/1");
    expect(last()[0]).toBe("/rag-profiles/p%2F1/versions");
    await ragProfiles.rollbackRagProfile("p/1", { version: 2 } as never);
    expect(last()).toEqual([
      "/rag-profiles/p%2F1/rollback",
      { method: "POST", json: { version: 2 } },
    ]);
    await ragProfiles.resolveRagProfile("c1");
    expect(last()).toEqual([
      "/rag-profiles/resolve",
      { query: { collection_id: "c1" } },
    ]);
    await ragProfiles.resolveRagProfile();
    expect(last()[1]).toEqual({ query: { collection_id: undefined } });
    await ragProfiles.listCollectionOverrides();
    expect(last()[0]).toBe("/rag-profiles/overrides/collections");
    await ragProfiles.setCollectionOverride("c/1", { profile: "x" } as never);
    expect(last()).toEqual([
      "/rag-profiles/overrides/collections/c%2F1",
      { method: "PUT", json: { profile: "x" } },
    ]);
    await ragProfiles.deleteCollectionOverride("c/1");
    expect(last()).toEqual([
      "/rag-profiles/overrides/collections/c%2F1",
      { method: "DELETE" },
    ]);
  });
});

describe("roles client", () => {
  it("normalizes the permission catalog", async () => {
    apiRequest.mockResolvedValue({
      items: [{ permission: "p", category: "c", description: "d" }, null],
      total: 5,
    });
    const out = await roles.listPermissions();
    expect(last()).toEqual([
      "/admin/roles/permissions",
      { method: "GET", retry: false },
    ]);
    expect(out.total).toBe(5);
    expect(out.items).toEqual([
      { permission: "p", category: "c", description: "d" },
      { permission: "", category: "", description: "" },
    ]);
    apiRequest.mockResolvedValue("junk");
    expect(await roles.listPermissions()).toEqual({ items: [], total: 0 });
    apiRequest.mockResolvedValue({ items: [{}] });
    expect((await roles.listPermissions()).total).toBe(1);
  });

  it("normalizes builtin and custom roles", async () => {
    apiRequest.mockResolvedValue({
      builtin_roles: [
        {
          role: "admin",
          label: "Admin",
          description: "d",
          permissions: ["a", 1],
        },
        null,
      ],
      custom_roles: [
        {
          id: "r1",
          organization_id: "o",
          name: "N",
          description: "d",
          base_role: "member",
          permissions: ["x", 2],
          created_by_id: "u",
          created_at: "c",
          updated_at: "up",
        },
        null,
      ],
    });
    const out = await roles.listRoles();
    expect(out.builtin_roles).toEqual([
      {
        role: "admin",
        label: "Admin",
        description: "d",
        permissions: ["a"],
        is_builtin: true,
      },
      {
        role: "",
        label: "",
        description: "",
        permissions: [],
        is_builtin: true,
      },
    ]);
    expect(out.custom_roles[0]).toEqual({
      id: "r1",
      organization_id: "o",
      name: "N",
      description: "d",
      base_role: "member",
      permissions: ["x"],
      created_by_id: "u",
      created_at: "c",
      updated_at: "up",
      is_builtin: false,
    });
    expect(out.custom_roles[1]).toEqual({
      id: "",
      organization_id: "",
      name: "",
      description: null,
      base_role: null,
      permissions: [],
      created_by_id: null,
      created_at: "",
      updated_at: "",
      is_builtin: false,
    });
    apiRequest.mockResolvedValue(null);
    expect(await roles.listRoles()).toEqual({
      builtin_roles: [],
      custom_roles: [],
    });
  });

  it("covers custom role CRUD", async () => {
    apiRequest.mockResolvedValue({ id: "r1" });
    expect((await roles.getCustomRole("r/1")).id).toBe("r1");
    expect(last()).toEqual([
      "/admin/roles/r%2F1",
      { method: "GET", retry: false },
    ]);
    await roles.createCustomRole({ name: "n", permissions: ["p"] } as never);
    expect(last()).toEqual([
      "/admin/roles",
      {
        method: "POST",
        json: {
          name: "n",
          description: null,
          base_role: null,
          permissions: ["p"],
        },
        retry: false,
      },
    ]);
    await roles.updateCustomRole("r/1", { name: "m" } as never);
    expect(last()).toEqual([
      "/admin/roles/r%2F1",
      { method: "PATCH", json: { name: "m" }, retry: false },
    ]);
    await roles.deleteCustomRole("r/1");
    expect(last()).toEqual([
      "/admin/roles/r%2F1",
      { method: "DELETE", retry: false },
    ]);
  });
});

describe("safety-evals client", () => {
  it("covers all endpoints", async () => {
    await safety.createSafetyEvalCase({ prompt: "p" } as never);
    expect(last()).toEqual([
      "/safety-evals/cases",
      { method: "POST", json: { prompt: "p" } },
    ]);
    await safety.listSafetyEvalCases({
      suite_name: "s",
      violation_type: "v",
      limit: 1,
      offset: 2,
    });
    expect(last()).toEqual([
      "/safety-evals/cases",
      { query: { suite_name: "s", violation_type: "v", limit: 1, offset: 2 } },
    ]);
    await safety.listSafetyEvalCases();
    expect(last()[1]).toEqual({
      query: {
        suite_name: undefined,
        violation_type: undefined,
        limit: undefined,
        offset: undefined,
      },
    });
    await safety.triggerSafetyEvalRun({ suite_name: "s" } as never);
    expect(last()).toEqual([
      "/safety-evals/runs",
      { method: "POST", json: { suite_name: "s" } },
    ]);
    await safety.listSafetyEvalRuns({ suite_name: "s", limit: 3, offset: 1 });
    expect(last()).toEqual([
      "/safety-evals/runs",
      { query: { suite_name: "s", limit: 3, offset: 1 } },
    ]);
    await safety.listSafetyEvalRuns();
    expect(last()[1]).toEqual({
      query: { suite_name: undefined, limit: undefined, offset: undefined },
    });
    await safety.getSafetyEvalRunDetail("r/1", { limit: 2, offset: 3 });
    expect(last()).toEqual([
      "/safety-evals/runs/r%2F1",
      { query: { limit: 2, offset: 3 } },
    ]);
    await safety.getSafetyEvalRunDetail("r/1");
    expect(last()[1]).toEqual({
      query: { limit: undefined, offset: undefined },
    });
    await safety.getSafetyEvalReport("r/1");
    expect(last()[0]).toBe("/safety-evals/runs/r%2F1/report");
  });
});

describe("scim, sso, shares and session clients", () => {
  it("covers SCIM", async () => {
    await scim.getSCIMConfig();
    expect(last()[0]).toBe("/admin/scim");
    await scim.enableSCIM();
    expect(last()).toEqual(["/admin/scim/enable", { method: "POST" }]);
    await scim.rotateSCIMToken();
    expect(last()).toEqual(["/admin/scim/rotate-token", { method: "POST" }]);
    apiRequestVoid.mockResolvedValue(undefined);
    await scim.disableSCIM();
    expect(apiRequestVoid).toHaveBeenLastCalledWith("/admin/scim", {
      method: "DELETE",
    });
    await scim.listDomainVerifications();
    expect(last()[0]).toBe("/admin/scim/domains");
    await scim.initiateDomainVerification({ domain: "a.test" } as never);
    expect(last()).toEqual([
      "/admin/scim/domains",
      { method: "POST", json: { domain: "a.test" } },
    ]);
    await scim.checkDomainVerification("v1");
    expect(last()).toEqual([
      "/admin/scim/domains/v1/check",
      { method: "POST" },
    ]);
    await scim.deleteDomainVerification("v1");
    expect(apiRequestVoid).toHaveBeenLastCalledWith("/admin/scim/domains/v1", {
      method: "DELETE",
    });
  });

  it("covers SSO", async () => {
    await sso.getSSOConfig();
    expect(last()[0]).toBe("/admin/sso");
    await sso.upsertSSOConfig({ idp: "x" } as never);
    expect(last()).toEqual([
      "/admin/sso",
      { method: "PUT", json: { idp: "x" } },
    ]);
    await sso.deleteSSOConfig();
    expect(last()).toEqual(["/admin/sso", { method: "DELETE" }]);
    await sso.testSSOConnection({ idp: "x" } as never);
    expect(last()).toEqual([
      "/admin/sso/test-connection",
      { method: "POST", json: { idp: "x" } },
    ]);
    await sso.discoverSSO("a@b.test");
    expect(last()).toEqual([
      "/auth/sso/discover",
      {
        method: "POST",
        json: { email: "a@b.test" },
        attachAuth: false,
        attachOrganizationId: false,
        retry: false,
      },
    ]);
  });

  it("covers chat shares", async () => {
    await shares.createChatShare("s/1", { password: "p" } as never);
    expect(last()).toEqual([
      "/chat/sessions/s%2F1/shares",
      { method: "POST", json: { password: "p" } },
    ]);
    await shares.createChatShare("s/1");
    expect((last()[1] as { json: unknown }).json).toEqual({});
    await shares.listChatShares("s/1");
    expect(last()[0]).toBe("/chat/sessions/s%2F1/shares");
    await shares.revokeChatShare("s/1", "h/1");
    expect(last()).toEqual([
      "/chat/sessions/s%2F1/shares/h%2F1",
      { method: "DELETE" },
    ]);
    await shares.getSharedSession("t/k");
    expect(last()[0]).toBe("/chat/shared/t%2Fk");
  });

  it("delegates session storage helpers", () => {
    authSession.readSessionFromStorage.mockReturnValueOnce(null);
    expect(session.getSessionSnapshot()).toEqual({
      isAuthenticated: false,
      session: null,
    });
    const stored = { userId: "u", role: "admin" };
    authSession.readSessionFromStorage.mockReturnValueOnce(stored);
    expect(session.getSessionSnapshot()).toEqual({
      isAuthenticated: true,
      session: stored,
    });
    session.persistSession(stored as never);
    expect(authSession.writeSessionToStorage).toHaveBeenCalledWith(stored);
    session.clearSession();
    expect(authSession.clearSessionStorage).toHaveBeenCalledTimes(1);
  });
});

describe("security client", () => {
  const S = {
    sessions: "NEXT_PUBLIC_SECURITY_SESSIONS_URL",
    revoke: "NEXT_PUBLIC_SECURITY_REVOKE_SESSION_URL",
    revokeAll: "NEXT_PUBLIC_SECURITY_REVOKE_ALL_SESSIONS_URL",
    policy: "NEXT_PUBLIC_SECURITY_LOGIN_POLICY_URL",
    posture: "NEXT_PUBLIC_SECURITY_POSTURE_URL",
    audit: "NEXT_PUBLIC_SECURITY_AUDIT_URL",
  };

  it("throws typed errors when endpoints are not configured", async () => {
    const cases: Array<[() => Promise<unknown>, string]> = [
      [() => security.getSessions(), "sessionsEnabled"],
      [() => security.revokeSession("s"), "revokeSessionEnabled"],
      [() => security.revokeAllOtherSessions(), "revokeAllSessionsEnabled"],
      [() => security.getLoginPolicy(), "loginPolicyEnabled"],
      [() => security.updateLoginPolicy({}), "loginPolicyEnabled"],
      [() => security.getSecurityPosture(), "postureEnabled"],
      [() => security.getRecentAuditEvents(), "auditEnabled"],
    ];
    for (const [fn, key] of cases) {
      const err = await fn().catch((e: unknown) => e);
      expect(security.isSecurityEndpointUnavailableError(err)).toBe(true);
      expect((err as { endpointKey: string }).endpointKey).toBe(key);
    }
    expect(apiRequest).not.toHaveBeenCalled();
  });

  it("normalizes session lists from arrays and items", async () => {
    env[S.sessions] = "/sessions";
    apiRequest.mockResolvedValue([
      {
        id: "s1",
        device: "Mac",
        ip_address: " 1.2.3.4 ",
        location: "DE",
        created_at: "c",
        last_active_at: "l",
        is_current: true,
      },
    ]);
    expect(await security.getSessions()).toEqual([
      {
        id: "s1",
        device: "Mac",
        ip_address: "1.2.3.4",
        location: "DE",
        created_at: "c",
        last_active_at: "l",
        is_current: true,
      },
    ]);
    apiRequest.mockResolvedValue({ items: [{}] });
    expect(await security.getSessions()).toEqual([
      {
        id: "",
        device: "Unknown device",
        ip_address: null,
        location: null,
        created_at: null,
        last_active_at: null,
        is_current: false,
      },
    ]);
    apiRequest.mockResolvedValue(null);
    expect(await security.getSessions()).toEqual([]);
  });

  it("revokes sessions", async () => {
    env[S.revoke] = "/sessions";
    env[S.revokeAll] = "/sessions/revoke-all";
    await security.revokeSession("s/1");
    expect(last()).toEqual([
      "/sessions/s%2F1",
      { method: "DELETE", retry: false },
    ]);
    await security.revokeAllOtherSessions();
    expect(last()).toEqual([
      "/sessions/revoke-all",
      { method: "POST", retry: false },
    ]);
  });

  it("normalizes login policy and sends the step-up header", async () => {
    env[S.policy] = "/policy";
    apiRequest.mockResolvedValue({
      domain_allowlist: ["a.test", 1],
      session_timeout_hours: 8,
      sso_required: true,
      invite_only: true,
      mfa_required: true,
      mfa_grace_period_days: 3,
      mfa_required_since: "t",
    });
    expect(await security.getLoginPolicy()).toEqual({
      domain_allowlist: ["a.test"],
      session_timeout_hours: 8,
      sso_required: true,
      invite_only: true,
      mfa_required: true,
      mfa_grace_period_days: 3,
      mfa_required_since: "t",
    });
    apiRequest.mockResolvedValue({
      domain_allowlist: "x",
      session_timeout_hours: -1,
    });
    expect(
      await security.updateLoginPolicy({ mfa_required: true }, "step"),
    ).toEqual({
      domain_allowlist: [],
      session_timeout_hours: null,
      sso_required: false,
      invite_only: false,
      mfa_required: false,
      mfa_grace_period_days: 7,
      mfa_required_since: null,
    });
    expect(last()).toEqual([
      "/policy",
      {
        method: "PATCH",
        json: { mfa_required: true },
        headers: { "X-Rudix-Step-Up": "step" },
        retry: false,
      },
    ]);
    await security.updateLoginPolicy({}, null);
    expect(last()[1]).toMatchObject({ headers: undefined });
  });

  it("normalizes posture and audit events", async () => {
    env[S.posture] = "/posture";
    env[S.audit] = "/audit";
    apiRequest.mockResolvedValue({
      prompt_injection_protection: true,
      citation_validation: false,
      tenant_isolation: true,
      output_validation: false,
      tool_policy_enforced: true,
      last_audit_at: " t ",
    });
    expect(await security.getSecurityPosture()).toEqual({
      prompt_injection_protection: true,
      citation_validation: false,
      tenant_isolation: true,
      output_validation: false,
      tool_policy_enforced: true,
      last_audit_at: "t",
    });
    apiRequest.mockResolvedValue({ citation_validation: "yes" });
    expect(await security.getSecurityPosture()).toEqual({
      prompt_injection_protection: null,
      citation_validation: null,
      tenant_isolation: null,
      output_validation: null,
      tool_policy_enforced: null,
      last_audit_at: null,
    });

    apiRequest.mockResolvedValue([
      {
        id: "a1",
        event_type: "login",
        actor_email: "a@b.test",
        created_at: "c",
        summary: "s",
      },
    ]);
    expect(await security.getRecentAuditEvents()).toEqual([
      {
        id: "a1",
        event_type: "login",
        actor_email: "a@b.test",
        created_at: "c",
        summary: "s",
      },
    ]);
    expect(last()).toEqual([
      "/audit",
      { method: "GET", query: { limit: 5 }, retry: false },
    ]);
    apiRequest.mockResolvedValue({ items: [{}] });
    expect((await security.getRecentAuditEvents())[0]).toEqual({
      id: "",
      event_type: "",
      actor_email: null,
      created_at: "",
      summary: "",
    });
    apiRequest.mockResolvedValue("x");
    expect(await security.getRecentAuditEvents()).toEqual([]);
  });
});

describe("service-accounts client", () => {
  it("normalizes accounts", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          id: "a1",
          organization_id: "o",
          name: "n",
          description: "d",
          environment: "staging",
          scopes: ["s", 1],
          is_active: true,
          last_used_at: "l",
          created_by_id: "u",
          created_at: "c",
          updated_at: "up",
        },
        null,
      ],
      total: 7,
    });
    const out = await serviceAccounts.listServiceAccounts();
    expect(last()).toEqual([
      "/admin/service-accounts",
      { method: "GET", retry: false },
    ]);
    expect(out.total).toBe(7);
    expect(out.items[0]).toEqual({
      id: "a1",
      organization_id: "o",
      name: "n",
      description: "d",
      environment: "staging",
      scopes: ["s"],
      is_active: true,
      last_used_at: "l",
      created_by_id: "u",
      created_at: "c",
      updated_at: "up",
    });
    expect(out.items[1]).toEqual({
      id: "",
      organization_id: "",
      name: "",
      description: null,
      environment: "production",
      scopes: [],
      is_active: false,
      last_used_at: null,
      created_by_id: null,
      created_at: "",
      updated_at: "",
    });
    apiRequest.mockResolvedValue(null);
    expect(await serviceAccounts.listServiceAccounts()).toEqual({
      items: [],
      total: 0,
    });
    apiRequest.mockResolvedValue({ items: [{}] });
    expect((await serviceAccounts.listServiceAccounts()).total).toBe(1);
  });

  it("covers account commands", async () => {
    apiRequest.mockResolvedValue({ id: "a1" });
    await serviceAccounts.getServiceAccount("a/1");
    expect(last()[0]).toBe("/admin/service-accounts/a%2F1");
    await serviceAccounts.createServiceAccount({
      name: "n",
      scopes: ["s"],
    } as never);
    expect(last()).toEqual([
      "/admin/service-accounts",
      {
        method: "POST",
        json: {
          name: "n",
          description: null,
          environment: "production",
          scopes: ["s"],
        },
        retry: false,
      },
    ]);
    await serviceAccounts.updateServiceAccount("a/1", { name: "m" } as never);
    expect(last()[1]).toEqual({
      method: "PATCH",
      json: { name: "m" },
      retry: false,
    });
    await serviceAccounts.deactivateServiceAccount("a/1");
    expect(last()).toEqual([
      "/admin/service-accounts/a%2F1/deactivate",
      { method: "POST", retry: false },
    ]);
    await serviceAccounts.reactivateServiceAccount("a/1");
    expect(last()[0]).toBe("/admin/service-accounts/a%2F1/reactivate");
  });

  it("normalizes tokens", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          id: "t1",
          service_account_id: "a1",
          name: "n",
          token_prefix: "svc_",
          status: "revoked",
          expires_at: "e",
          last_used_at: "l",
          created_by_id: "u",
          created_at: "c",
          updated_at: "up",
        },
        null,
      ],
      total: 3,
    });
    const out = await serviceAccounts.listTokens("a/1");
    expect(last()[0]).toBe("/admin/service-accounts/a%2F1/tokens");
    expect(out.total).toBe(3);
    expect(out.items[0]).toMatchObject({
      id: "t1",
      service_account_id: "a1",
      token_prefix: "svc_",
      status: "revoked",
      expires_at: "e",
    });
    expect(out.items[1]).toEqual({
      id: "",
      service_account_id: "",
      name: "",
      token_prefix: "",
      status: "active",
      expires_at: null,
      last_used_at: null,
      created_by_id: null,
      created_at: "",
      updated_at: "",
    });
    apiRequest.mockResolvedValue(undefined);
    expect(await serviceAccounts.listTokens("a1")).toEqual({
      items: [],
      total: 0,
    });
    apiRequest.mockResolvedValue({ items: [{}] });
    expect((await serviceAccounts.listTokens("a1")).total).toBe(1);
  });

  it("creates, revokes and rotates tokens", async () => {
    apiRequest.mockResolvedValue({ id: "t1", raw_token: "svc_secret" });
    const created = await serviceAccounts.createToken("a/1", {
      name: "n",
    } as never);
    expect(created.raw_token).toBe("svc_secret");
    expect(last()).toEqual([
      "/admin/service-accounts/a%2F1/tokens",
      { method: "POST", json: { name: "n", expires_at: null }, retry: false },
    ]);
    await serviceAccounts.revokeToken("a/1", "t/1");
    expect(last()).toEqual([
      "/admin/service-accounts/a%2F1/tokens/t%2F1",
      { method: "DELETE", retry: false },
    ]);
    apiRequest.mockResolvedValue({ id: "t2" });
    expect((await serviceAccounts.rotateToken("a/1", "t/1")).raw_token).toBe(
      "",
    );
    expect(last()).toEqual([
      "/admin/service-accounts/a%2F1/tokens/t%2F1/rotate",
      { method: "POST", retry: false },
    ]);
  });
});

describe("source-health and trust analytics clients", () => {
  it("validates the error detail and sends export queries", async () => {
    apiRequest.mockResolvedValue({
      source_type: "file",
      source_id: "s1",
      source_name: "a.pdf",
      status: "failed",
      extraction_warnings: ["w"],
      table_warnings: [],
    });
    const detail = await sourceHealth.getSourceHealthError("file", "s/1");
    expect(detail.extraction_warnings).toEqual(["w"]);
    expect(last()).toEqual([
      "/admin/source-health/sources/file/s%2F1/error",
      { method: "GET", retry: false },
    ]);
    apiRequest.mockResolvedValue({ source_type: "bogus" });
    await expect(
      sourceHealth.getSourceHealthError("file", "s1"),
    ).rejects.toThrow();
    await sourceHealth.exportSourceHealth({
      source_type: "file",
      status: "failed",
      page: 2,
    });
    expect(last()).toEqual([
      "/admin/source-health/export",
      {
        method: "GET",
        query: expect.objectContaining({
          source_type: "file",
          status: "failed",
          page: 2,
          q: undefined,
        }),
        responseType: "blob",
        retry: false,
      },
    ]);
    await sourceHealth.exportSourceHealth();
    expect(last()[1]).toMatchObject({ responseType: "blob" });
  });

  it("builds trust analytics queries", async () => {
    await trust.getTrustAnalytics({ from: "a", to: "b" });
    expect(last()[0]).toBe("/admin/trust-analytics?from=a&to=b");
    await trust.getTrustAnalytics({ to: "b" });
    expect(last()[0]).toBe("/admin/trust-analytics?to=b");
    await trust.getTrustAnalytics();
    expect(last()[0]).toBe("/admin/trust-analytics");
  });
});

describe("verified-answers client", () => {
  it("covers workflow, history and retrieval endpoints", async () => {
    await verified.submitForReview("a/1");
    expect(last()).toEqual([
      "/verified-answers/a%2F1/submit-for-review",
      { method: "POST" },
    ]);
    await verified.approveVerifiedAnswer("a/1", "ok");
    expect(last()).toEqual([
      "/verified-answers/a%2F1/approve",
      { method: "POST", json: { note: "ok" } },
    ]);
    await verified.approveVerifiedAnswer("a/1");
    expect((last()[1] as { json: unknown }).json).toEqual({ note: null });
    await verified.rejectVerifiedAnswer("a/1", "bad");
    expect(last()).toEqual([
      "/verified-answers/a%2F1/reject",
      { method: "POST", json: { note: "bad" } },
    ]);
    await verified.publishVerifiedAnswer("a/1");
    expect(last()).toEqual([
      "/verified-answers/a%2F1/publish",
      { method: "POST" },
    ]);
    await verified.listVerifiedAnswerVersions("a/1");
    expect(last()[0]).toBe("/verified-answers/a%2F1/versions");
    await verified.createVerifiedAnswerFromMessage("m/1", { q: 1 } as never);
    expect(last()).toEqual([
      "/verified-answers/from-message/m%2F1",
      { method: "POST", json: { q: 1 } },
    ]);
    await verified.searchVerifiedAnswers("hello", {
      collection_id: "c",
      limit: 3,
    });
    expect(last()).toEqual([
      "/verified-answers/search/match",
      { query: { query: "hello", collection_id: "c", limit: 3 } },
    ]);
    await verified.searchVerifiedAnswers("hello");
    expect(last()[1]).toEqual({
      query: { query: "hello", collection_id: undefined, limit: undefined },
    });
    await verified.deprecateVerifiedAnswer("a/1");
    expect(last()).toEqual([
      "/verified-answers/a%2F1/deprecate",
      { method: "POST" },
    ]);
    await verified.restoreVerifiedAnswer("a/1");
    expect(last()[0]).toBe("/verified-answers/a%2F1/restore");
    await verified.duplicateVerifiedAnswer("a/1");
    expect(last()[0]).toBe("/verified-answers/a%2F1/duplicate");
    await verified.createVerifiedAnswerFromFeedback("i/1", { q: 2 } as never);
    expect(last()).toEqual([
      "/verified-answers/from-feedback/i%2F1",
      { method: "POST", json: { q: 2 } },
    ]);
  });
});

describe("webhooks client", () => {
  it("normalizes webhooks and defaults", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          id: "w1",
          organization_id: "o",
          name: "n",
          description: "d",
          url: "https://x.test",
          secret_prefix: "whsec_",
          event_types: ["a", 1],
          status: "disabled",
          retry_policy: { max_attempts: 2, backoff_seconds: 3 },
          created_by_id: "u",
          created_at: "c",
          updated_at: "up",
        },
        null,
      ],
      total: 4,
    });
    const out = await webhooks.listWebhooks();
    expect(last()).toEqual([
      "/admin/webhooks",
      { method: "GET", retry: false },
    ]);
    expect(out.total).toBe(4);
    expect(out.items[0]).toEqual({
      id: "w1",
      organization_id: "o",
      name: "n",
      description: "d",
      url: "https://x.test",
      secret_prefix: "whsec_",
      is_signed: false,
      event_types: ["a"],
      status: "disabled",
      retry_policy: { max_attempts: 2, backoff_seconds: 3 },
      created_by_id: "u",
      created_at: "c",
      updated_at: "up",
    });
    expect(out.items[1]).toEqual({
      id: "",
      organization_id: "",
      name: "",
      description: null,
      url: "",
      secret_prefix: "",
      is_signed: false,
      event_types: [],
      status: "active",
      retry_policy: { max_attempts: 5, backoff_seconds: 60 },
      created_by_id: null,
      created_at: "",
      updated_at: "",
    });
    apiRequest.mockResolvedValue(null);
    expect(await webhooks.listWebhooks()).toEqual({ items: [], total: 0 });
    apiRequest.mockResolvedValue({ items: [{}] });
    expect((await webhooks.listWebhooks()).total).toBe(1);
  });

  it("covers webhook commands", async () => {
    apiRequest.mockResolvedValue({ id: "w1", raw_secret: "whsec_x" });
    expect((await webhooks.getWebhook("w/1")).id).toBe("w1");
    expect(last()[0]).toBe("/admin/webhooks/w%2F1");
    const created = await webhooks.createWebhook({
      name: "n",
      url: "u",
      event_types: ["e"],
    } as never);
    expect(created.raw_secret).toBe("whsec_x");
    expect(last()[1]).toEqual({
      method: "POST",
      json: {
        name: "n",
        description: null,
        url: "u",
        event_types: ["e"],
        retry_policy: { max_attempts: 5, backoff_seconds: 60 },
      },
      retry: false,
    });
    await webhooks.createWebhook({
      name: "n",
      url: "u",
      event_types: [],
      retry_policy: { max_attempts: 1, backoff_seconds: 1 },
    } as never);
    expect(
      (last()[1] as { json: { retry_policy: unknown } }).json.retry_policy,
    ).toEqual({
      max_attempts: 1,
      backoff_seconds: 1,
    });
    await webhooks.updateWebhook("w/1", { name: "m" } as never);
    expect(last()[1]).toEqual({
      method: "PATCH",
      json: { name: "m" },
      retry: false,
    });
    await webhooks.deleteWebhook("w/1");
    expect(last()[1]).toEqual({ method: "DELETE", retry: false });
    apiRequest.mockResolvedValue({ id: "w2" });
    expect((await webhooks.rotateWebhookSecret("w/1")).raw_secret).toBe("");
    apiRequest.mockResolvedValue("junk");
    expect((await webhooks.rotateWebhookSecret("w/1")).raw_secret).toBe("");
    expect(last()[0]).toBe("/admin/webhooks/w%2F1/rotate-secret");
  });

  it("normalizes deliveries from test and delivery listing", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          id: "d1",
          webhook_id: "w1",
          organization_id: "o",
          event_type: "e",
          payload: { a: 1 },
          status: "delivered",
          http_status_code: 200,
          response_body: "ok",
          attempt_count: 2,
          next_retry_at: "n",
          error_message: "m",
          created_at: "c",
          updated_at: "u",
        },
        { status: "failed" },
        null,
      ],
      total: 3,
      next_cursor: "cur",
    });
    const tested = await webhooks.testWebhook("w/1");
    expect(last()).toEqual([
      "/admin/webhooks/w%2F1/test",
      { method: "POST", retry: false },
    ]);
    expect(tested.total).toBe(3);
    expect(tested.next_cursor).toBe("cur");
    expect(tested.items[0]).toEqual({
      id: "d1",
      webhook_id: "w1",
      organization_id: "o",
      event_type: "e",
      payload: { a: 1 },
      status: "delivered",
      http_status_code: 200,
      response_body: "ok",
      attempt_count: 2,
      next_retry_at: "n",
      error_message: "m",
      created_at: "c",
      updated_at: "u",
    });
    expect(tested.items[1].status).toBe("failed");
    expect(tested.items[2]).toEqual({
      id: "",
      webhook_id: "",
      organization_id: "",
      event_type: "",
      payload: {},
      status: "pending",
      http_status_code: null,
      response_body: null,
      attempt_count: 0,
      next_retry_at: null,
      error_message: null,
      created_at: "",
      updated_at: "",
    });
    apiRequest.mockResolvedValue({ items: [], total: 12, next_cursor: "c2" });
    expect(await webhooks.listWebhookDeliveries("w1")).toEqual({
      items: [],
      total: 12,
      next_cursor: "c2",
    });
    apiRequest.mockResolvedValue({ items: [{}] });
    const listed = await webhooks.listWebhookDeliveries("w/1");
    expect(last()[0]).toBe("/admin/webhooks/w%2F1/deliveries");
    expect(listed).toMatchObject({ total: 1, next_cursor: null });
    apiRequest.mockResolvedValue(null);
    expect(await webhooks.listWebhookDeliveries("w1")).toEqual({
      items: [],
      total: 0,
      next_cursor: null,
    });
    expect(await webhooks.testWebhook("w1")).toEqual({
      items: [],
      total: 0,
      next_cursor: null,
    });
    apiRequest.mockResolvedValue({ items: [{}] });
    expect((await webhooks.testWebhook("w1")).total).toBe(1);
  });
});

describe("workspace portability client", () => {
  it("covers job listing, create and download", async () => {
    await portability.listWorkspacePortabilityJobs({ limit: 5, offset: 1 });
    expect(last()).toEqual([
      "/admin/portability/jobs",
      { query: { limit: 5, offset: 1 } },
    ]);
    await portability.listWorkspacePortabilityJobs();
    expect(last()[1]).toEqual({ query: undefined });
    await portability.createWorkspaceExport({
      sections: ["settings"],
    } as never);
    expect(last()).toEqual([
      "/admin/portability/exports",
      {
        method: "POST",
        json: { sections: ["settings"] },
        authRetry: "never",
      },
    ]);
    await portability.createWorkspaceImport({ job: "j" } as never);
    expect(last()).toEqual([
      "/admin/portability/imports",
      { method: "POST", json: { job: "j" }, authRetry: "never" },
    ]);
    await portability.downloadWorkspacePortabilityArtifact("j/1");
    expect(last()).toEqual([
      "/admin/portability/jobs/j%2F1/download",
      { responseType: "blob" },
    ]);
  });
});
