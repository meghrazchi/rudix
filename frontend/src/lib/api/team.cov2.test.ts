import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/lib/api/request", () => ({
  apiRequest: (...args: unknown[]) => apiRequest(...args),
}));

const env: Record<string, string | undefined> = {};
vi.mock("@/lib/public-env", () => ({
  publicEnv: (key: string, fallback?: string) => env[key] ?? fallback,
}));

const runtime = { allowUnavailable: false };
vi.mock("@/lib/runtime-config", () => ({
  getFrontendRuntimeConfig: () => ({
    features: { unavailableBackendEndpoints: runtime.allowUnavailable },
  }),
}));

import * as accessDebugger from "@/lib/api/access-debugger";
import * as team from "@/lib/api/team";
import * as invitations from "@/lib/api/team-invitations";

type Call = [string, Record<string, unknown> | undefined];
function last(): Call {
  return apiRequest.mock.calls.at(-1) as Call;
}

const K = {
  list: "NEXT_PUBLIC_TEAM_MEMBERS_LIST_URL",
  invite: "NEXT_PUBLIC_TEAM_MEMBERS_INVITE_URL",
  role: "NEXT_PUBLIC_TEAM_MEMBER_ROLE_UPDATE_URL_TEMPLATE",
  remove: "NEXT_PUBLIC_TEAM_MEMBER_REMOVE_URL_TEMPLATE",
  password: "NEXT_PUBLIC_TEAM_MEMBER_SET_PASSWORD_URL_TEMPLATE",
  invitations: "NEXT_PUBLIC_TEAM_INVITATIONS_URL",
  accept: "NEXT_PUBLIC_TEAM_INVITATIONS_ACCEPT_URL",
};

beforeEach(() => {
  apiRequest.mockReset();
  apiRequest.mockResolvedValue({});
  for (const k of Object.keys(env)) delete env[k];
  runtime.allowUnavailable = false;
});

describe("team client", () => {
  it("normalizes roles and statuses", () => {
    expect(team.normalizeRole("admin")).toBe("admin");
    expect(team.normalizeRole("root")).toBe("viewer");
    expect(team.normalizeRole(5)).toBe("viewer");
    for (const s of ["active", "invited", "disabled", "suspended"]) {
      expect(team.normalizeStatus(s)).toBe(s);
    }
    expect(team.normalizeStatus("gone")).toBe("unknown");
  });

  it("computes capabilities for both feature modes", () => {
    env[K.list] = "/m";
    env[K.invite] = "/i";
    env[K.role] = "/r";
    expect(team.getTeamCapabilities()).toEqual({
      listMembersEnabled: false,
      inviteEnabled: false,
      updateRoleEnabled: false,
      removeMemberEnabled: false,
    });
    env[K.remove] = "/d";
    expect(Object.values(team.getTeamCapabilities())).toEqual([
      true,
      true,
      true,
      true,
    ]);
    for (const k of Object.keys(env)) delete env[k];
    runtime.allowUnavailable = true;
    env[K.invite] = "/i";
    expect(team.getTeamCapabilities()).toEqual({
      listMembersEnabled: false,
      inviteEnabled: true,
      updateRoleEnabled: false,
      removeMemberEnabled: false,
    });
  });

  it("treats whitespace-only endpoint values as unconfigured", async () => {
    env[K.list] = "   ";
    const err = await team.listTeamMembers().catch((e: unknown) => e);
    expect(team.isTeamEndpointUnavailableError(err)).toBe(true);
    expect(apiRequest).not.toHaveBeenCalled();
  });

  it("throws typed errors for unconfigured endpoints", async () => {
    const cases: Array<[() => Promise<unknown>, string]> = [
      [() => team.listTeamMembers(), "listMembersEnabled"],
      [
        () => team.inviteTeamMember({ email: "a@b.c", role: "member" }),
        "inviteEnabled",
      ],
      [
        () => team.updateTeamMemberRole("m", { role: "admin" }),
        "updateRoleEnabled",
      ],
      [() => team.removeTeamMember("m"), "removeMemberEnabled"],
    ];
    for (const [fn, key] of cases) {
      const err = await fn().catch((e: unknown) => e);
      expect(team.isTeamEndpointUnavailableError(err)).toBe(true);
      expect((err as { endpointKey: string }).endpointKey).toBe(key);
    }
    expect(team.isTeamEndpointUnavailableError(new Error("x"))).toBe(false);
    await expect(team.setMemberPassword("m", "pw")).rejects.toThrow(
      "Set password endpoint not configured",
    );
    expect(apiRequest).not.toHaveBeenCalled();
  });

  it("sanitizes list params and normalizes members", async () => {
    env[K.list] = "/members";
    apiRequest.mockResolvedValue({
      items: [
        {
          member_id: " m1 ",
          user_id: " u1 ",
          name: " Ann ",
          email: " a@b.test ",
          role: "admin",
          custom_role_id: " cr ",
          status: "active",
          created_at: " c ",
          updated_at: " u ",
        },
        null,
        {
          member_id: "  ",
          email: "",
          name: " ",
          user_id: "",
          custom_role_id: " ",
        },
      ],
      total: 9,
      limit: 5,
      offset: 2,
    });
    const out = await team.listTeamMembers({
      limit: 10.7,
      offset: 0,
      search: " bob ",
      role: " admin ",
      status: " active ",
    });
    expect(last()).toEqual([
      "/members",
      {
        method: "GET",
        query: {
          limit: 10,
          offset: 0,
          search: "bob",
          role: "admin",
          status: "active",
        },
        retry: false,
      },
    ]);
    expect(out).toMatchObject({ total: 9, limit: 5, offset: 2 });
    expect(out.items[0]).toEqual({
      member_id: "m1",
      user_id: "u1",
      name: "Ann",
      email: "a@b.test",
      role: "admin",
      custom_role_id: "cr",
      status: "active",
      created_at: "c",
      updated_at: "u",
    });
    expect(out.items[1]).toEqual({
      member_id: "member-2",
      user_id: null,
      name: "unknown@example.com",
      email: "unknown@example.com",
      role: "viewer",
      custom_role_id: null,
      status: "unknown",
      created_at: null,
      updated_at: null,
    });
    expect(out.items[2]).toMatchObject({
      member_id: "member-3",
      user_id: null,
      custom_role_id: null,
    });
  });

  it("drops invalid list params and handles empty payloads", async () => {
    env[K.list] = "/members";
    apiRequest.mockResolvedValue("junk");
    expect(
      await team.listTeamMembers({
        limit: 0,
        offset: -1,
        search: "  ",
        role: "",
        status: " ",
      }),
    ).toEqual({ items: [], total: 0, limit: 0, offset: 0 });
    expect(last()[1]).toMatchObject({
      query: {
        limit: undefined,
        offset: undefined,
        search: undefined,
        role: undefined,
        status: undefined,
      },
    });
    await team.listTeamMembers({ limit: Number.NaN, offset: Number.NaN });
    expect(last()[1]).toMatchObject({
      query: { limit: undefined, offset: undefined },
    });
    apiRequest.mockResolvedValue({ items: [{}, {}], total: Number.NaN });
    const out = await team.listTeamMembers();
    expect(out).toMatchObject({ total: 2, limit: 2, offset: 0 });
  });

  it("invites members and normalizes the response", async () => {
    env[K.invite] = "/invite";
    apiRequest.mockResolvedValue({
      member: { member_id: "m1", email: "a@b.test", role: "member" },
      invited: false,
    });
    const out = await team.inviteTeamMember({
      email: "a@b.test",
      role: "member",
      name: "Ann",
    });
    expect(last()).toEqual([
      "/invite",
      {
        method: "POST",
        json: { email: "a@b.test", role: "member", name: "Ann" },
        retry: false,
      },
    ]);
    expect(out.invited).toBe(false);
    expect(out.member.member_id).toBe("m1");
    apiRequest.mockResolvedValue({ member_id: "m2", email: "c@d.test" });
    const flat = await team.inviteTeamMember({
      email: "c@d.test",
      role: "viewer",
    });
    expect(last()[1]).toMatchObject({
      json: { email: "c@d.test", role: "viewer" },
    });
    expect(flat.invited).toBe(true);
    expect(flat.member.member_id).toBe("m2");
    apiRequest.mockResolvedValue(null);
    expect(
      (await team.inviteTeamMember({ email: "x@y.z", role: "viewer" })).member
        .member_id,
    ).toBe("member-1");
  });

  it("resolves URL templates for role, removal and passwords", async () => {
    env[K.role] = "/members/{memberId}/role";
    env[K.remove] = "/members/";
    env[K.password] = "/members";
    apiRequest.mockResolvedValue({
      member: { member_id: "m/1", role: "admin" },
    });
    const member = await team.updateTeamMemberRole("m/1", { role: "admin" });
    expect(last()).toEqual([
      "/members/m%2F1/role",
      { method: "PATCH", json: { role: "admin" }, retry: false },
    ]);
    expect(member).toMatchObject({ member_id: "m/1", role: "admin" });
    apiRequest.mockResolvedValue({ member_id: "m2", role: "member" });
    expect(
      (await team.updateTeamMemberRole("m2", { role: "member" })).member_id,
    ).toBe("m2");
    expect(await team.removeTeamMember("m/1")).toEqual({ removed: true });
    expect(last()).toEqual([
      "/members/m%2F1",
      { method: "DELETE", retry: false },
    ]);
    await team.setMemberPassword("m/1", "pw");
    expect(last()).toEqual([
      "/members/m%2F1",
      { method: "POST", json: { password: "pw" }, retry: false },
    ]);
  });

  // Regression: updateTeamMemberRole read `(payload as Record).member` and threw a
  // TypeError when the backend answered with an empty (null) body; it now normalizes
  // to a member with defaults like inviteTeamMember does.
  it("tolerates an empty response body when updating a role", async () => {
    env[K.role] = "/members/{memberId}/role";
    apiRequest.mockResolvedValue(null);
    const member = await team.updateTeamMemberRole("m1", { role: "admin" });
    expect(member.role).toBe("viewer");
  });
});

describe("team invitations client", () => {
  it("treats a whitespace-only invitations URL as unconfigured", async () => {
    env[K.invitations] = "  ";
    expect((await invitations.listInvitations()).items).toEqual([]);
    expect(apiRequest).not.toHaveBeenCalled();
  });

  it("returns an empty page when invitations are not configured", async () => {
    expect(await invitations.listInvitations()).toEqual({
      items: [],
      total: 0,
      limit: 50,
      offset: 0,
    });
    expect(apiRequest).not.toHaveBeenCalled();
    await expect(invitations.resendInvitation("i1")).rejects.toThrow(
      "Team invitations endpoint not configured",
    );
    await expect(invitations.revokeInvitation("i1")).rejects.toThrow(
      "Team invitations endpoint not configured",
    );
    await expect(invitations.getTeamMemberDetail("m1")).rejects.toThrow(
      "Team members endpoint not configured",
    );
    await expect(invitations.deactivateTeamMember("m1")).rejects.toThrow(
      "Team members endpoint not configured",
    );
  });

  it("normalizes invitation lists", async () => {
    env[K.invitations] = "/invitations/";
    apiRequest.mockResolvedValue({
      items: [
        {
          invitation_id: "i1",
          organization_id: "o",
          email: "a@b.test",
          role: "admin",
          status: "accepted",
          expires_at: "e",
          invited_by_name: "Bob",
          resend_count: 2,
          last_sent_at: "l",
          accepted_at: "a",
          revoked_at: "r",
          created_at: "c",
          updated_at: "u",
        },
        null,
        { status: "bogus" },
      ],
      total: 10,
      limit: 5,
      offset: 5,
    });
    const out = await invitations.listInvitations({ limit: 5, offset: 5 });
    expect(last()).toEqual([
      "/invitations/",
      { method: "GET", query: { limit: 5, offset: 5 }, retry: false },
    ]);
    expect(out).toMatchObject({ total: 10, limit: 5, offset: 5 });
    expect(out.items).toHaveLength(2);
    expect(out.items[0]).toEqual({
      invitation_id: "i1",
      organization_id: "o",
      email: "a@b.test",
      role: "admin",
      status: "accepted",
      expires_at: "e",
      invited_by_name: "Bob",
      resend_count: 2,
      last_sent_at: "l",
      accepted_at: "a",
      revoked_at: "r",
      created_at: "c",
      updated_at: "u",
    });
    expect(out.items[1]).toEqual({
      invitation_id: "",
      organization_id: "",
      email: "",
      role: "member",
      status: "pending",
      expires_at: "",
      invited_by_name: null,
      resend_count: 0,
      last_sent_at: null,
      accepted_at: null,
      revoked_at: null,
      created_at: "",
      updated_at: "",
    });
    apiRequest.mockResolvedValue(null);
    expect(await invitations.listInvitations()).toEqual({
      items: [],
      total: 0,
      limit: 50,
      offset: 0,
    });
    apiRequest.mockResolvedValue({ items: [{}] });
    expect((await invitations.listInvitations()).total).toBe(1);
  });

  it("resends and revokes invitations", async () => {
    env[K.invitations] = "/invitations/";
    apiRequest.mockResolvedValue({ invitation_id: "i2", resent: false });
    expect(await invitations.resendInvitation("i/1")).toEqual({
      invitation_id: "i2",
      resent: false,
    });
    expect(last()).toEqual([
      "/invitations/i%2F1/resend",
      { method: "POST", retry: false },
    ]);
    apiRequest.mockResolvedValue(null);
    expect(await invitations.resendInvitation("i1")).toEqual({
      invitation_id: "i1",
      resent: true,
    });
    apiRequest.mockResolvedValue({ revoked: false });
    expect(await invitations.revokeInvitation("i/1")).toEqual({
      invitation_id: "i/1",
      revoked: false,
    });
    expect(last()[0]).toBe("/invitations/i%2F1/revoke");
    apiRequest.mockResolvedValue({ invitation_id: "i9" });
    expect(await invitations.revokeInvitation("i1")).toEqual({
      invitation_id: "i9",
      revoked: true,
    });
    apiRequest.mockResolvedValue(undefined);
    expect((await invitations.revokeInvitation("i1")).invitation_id).toBe("i1");
  });

  it("accepts invitations without auth headers", async () => {
    apiRequest.mockResolvedValue({
      accepted: false,
      email: "a@b.test",
      role: "admin",
      organization_name: "Acme",
      existing_account: true,
      password_set: true,
    });
    expect(await invitations.acceptInvitation("tok", "pw")).toEqual({
      accepted: false,
      email: "a@b.test",
      role: "admin",
      organization_name: "Acme",
      existing_account: true,
      password_set: true,
    });
    expect(last()).toEqual([
      "/team/invitations/accept",
      {
        method: "POST",
        json: { token: "tok", password: "pw" },
        attachAuth: false,
        attachOrganizationId: false,
        retry: false,
      },
    ]);
    env[K.accept] = " /custom/accept ";
    apiRequest.mockResolvedValue(null);
    expect(await invitations.acceptInvitation("tok", "pw")).toEqual({
      accepted: true,
      email: "",
      role: "member",
      organization_name: null,
      existing_account: false,
      password_set: false,
    });
    expect(last()[0]).toBe("/custom/accept");
  });

  it("reads and deactivates team members", async () => {
    env[K.list] = "/members/";
    apiRequest.mockResolvedValue({
      member_id: "m1",
      user_id: "u",
      name: "Ann",
      email: "a@b.test",
      role: "admin",
      custom_role_id: "cr",
      status: "active",
      is_active: false,
      provisioned_by: "scim",
      created_at: "c",
      updated_at: "u2",
    });
    const expected = {
      member_id: "m1",
      user_id: "u",
      name: "Ann",
      email: "a@b.test",
      role: "admin",
      custom_role_id: "cr",
      status: "active",
      is_active: false,
      provisioned_by: "scim",
      created_at: "c",
      updated_at: "u2",
    };
    expect(await invitations.getTeamMemberDetail("m/1")).toEqual(expected);
    expect(last()).toEqual(["/members/m%2F1", { method: "GET", retry: false }]);
    expect(await invitations.deactivateTeamMember("m/1")).toEqual(expected);
    expect(last()).toEqual([
      "/members/m%2F1/deactivate",
      { method: "POST", retry: false },
    ]);
    expect(await invitations.reactivateTeamMember("m/1")).toEqual(expected);
    expect(last()).toEqual([
      "/members/m%2F1/reactivate",
      { method: "POST", retry: false },
    ]);
    const defaults = {
      member_id: "m2",
      user_id: null,
      name: "",
      email: "",
      role: "viewer",
      custom_role_id: null,
      status: "unknown",
      is_active: true,
      provisioned_by: "manual",
      created_at: null,
      updated_at: null,
    };
    apiRequest.mockResolvedValue(null);
    expect(await invitations.getTeamMemberDetail("m2")).toEqual(defaults);
    expect(await invitations.deactivateTeamMember("m2")).toEqual(defaults);
  });
});

describe("access-debugger client", () => {
  it("searches users with normalization", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          user_id: "u1",
          display_name: "Ann",
          email: "a@b.test",
          role: "admin",
        },
        null,
      ],
      total: 2,
    });
    const out = await accessDebugger.searchOrgUsers({ q: "an", limit: 5 });
    expect(last()).toEqual([
      "/admin/access-debugger/users?q=an&limit=5",
      { method: "GET", retry: false },
    ]);
    expect(out.total).toBe(2);
    expect(out.items).toEqual([
      { user_id: "u1", display_name: "Ann", email: "a@b.test", role: "admin" },
      { user_id: "", display_name: null, email: "", role: "" },
    ]);
    apiRequest.mockResolvedValue(null);
    expect(await accessDebugger.searchOrgUsers()).toEqual({
      items: [],
      total: 0,
    });
    expect(last()[0]).toBe("/admin/access-debugger/users");
  });

  it("normalizes full simulation responses", async () => {
    apiRequest.mockResolvedValue({
      decision: "allow",
      extended_status: "inherited",
      matched_rule: "r",
      deny_reason: "d",
      subject_user_id: "u",
      subject_display_name: "Ann",
      subject_email: "a@b.test",
      subject_role: "admin",
      resource_type: "document",
      resource_id: "doc1",
      action: "read",
      trace: [{ rule: "t", outcome: "fail", detail: "x" }, null],
      reason_chain: [{ layer: "l", outcome: "deny", detail: "y" }, null],
      effective_permissions: ["p", 1],
      remediation: ["fix", 2],
      troubleshooting_links: [{ label: "L", href: "/h" }, null],
      request_id: "req",
    });
    const out = await accessDebugger.simulateAccess({
      user_id: "u",
      resource_type: "document",
      action: "read",
    } as never);
    expect(last()).toEqual([
      "/admin/access-debugger/simulate",
      {
        method: "POST",
        json: { user_id: "u", resource_type: "document", action: "read" },
        retry: false,
      },
    ]);
    expect(out).toEqual({
      decision: "allow",
      extended_status: "inherited",
      matched_rule: "r",
      deny_reason: "d",
      subject_user_id: "u",
      subject_display_name: "Ann",
      subject_email: "a@b.test",
      subject_role: "admin",
      resource_type: "document",
      resource_id: "doc1",
      action: "read",
      trace: [
        { rule: "t", outcome: "fail", detail: "x" },
        { rule: "", outcome: "pass", detail: null },
      ],
      reason_chain: [
        { layer: "l", outcome: "deny", detail: "y" },
        { layer: "", outcome: "pass", detail: null },
      ],
      effective_permissions: ["p"],
      remediation: ["fix"],
      troubleshooting_links: [
        { label: "L", href: "/h" },
        { label: "", href: "" },
      ],
      request_id: "req",
    });
  });

  it("denies by default for empty simulation responses", async () => {
    apiRequest.mockResolvedValue(undefined);
    expect(
      await accessDebugger.simulateAccess({ user_id: "u" } as never),
    ).toEqual({
      decision: "deny",
      extended_status: "unknown",
      matched_rule: "",
      deny_reason: null,
      subject_user_id: "",
      subject_display_name: null,
      subject_email: "",
      subject_role: "",
      resource_type: "",
      resource_id: null,
      action: "",
      trace: [],
      reason_chain: [],
      effective_permissions: [],
      remediation: [],
      troubleshooting_links: [],
      request_id: "",
    });
  });
});
