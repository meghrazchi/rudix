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

import * as organization from "@/lib/api/organization";
import * as permissions from "@/lib/api/permissions";
import * as access from "@/lib/api/permissions-access";
import * as pipeline from "@/lib/api/pipeline";
import * as profile from "@/lib/api/profile";
import * as promptTemplates from "@/lib/api/prompt-templates";
import * as qualityGates from "@/lib/api/quality-gates";
import * as queryAnalytics from "@/lib/api/query-analytics";

type Call = [string, Record<string, unknown> | undefined];
function last(): Call {
  return apiRequest.mock.calls.at(-1) as Call;
}

beforeEach(() => {
  apiRequest.mockReset();
  apiRequest.mockResolvedValue({ ok: true });
  for (const k of Object.keys(env)) delete env[k];
  runtime.allowUnavailable = false;
});

const ORG = {
  profile: "NEXT_PUBLIC_ORGANIZATION_PROFILE_URL",
  settings: "NEXT_PUBLIC_ORGANIZATION_SETTINGS_URL",
  ingestion: "NEXT_PUBLIC_ORGANIZATION_INGESTION_URL",
  transfer: "NEXT_PUBLIC_ORGANIZATION_TRANSFER_OWNERSHIP_URL",
  archive: "NEXT_PUBLIC_ORGANIZATION_ARCHIVE_URL",
  export: "NEXT_PUBLIC_ORGANIZATION_EXPORT_URL",
  delete: "NEXT_PUBLIC_ORGANIZATION_DELETE_URL",
};

describe("organization client", () => {
  it("requires core endpoints unless unavailable endpoints are allowed", () => {
    env[ORG.profile] = "/p";
    env[ORG.archive] = "/a";
    expect(organization.getOrganizationCapabilities()).toEqual({
      profileEnabled: false,
      settingsEnabled: false,
      ingestionEnabled: false,
      transferOwnershipEnabled: false,
      archiveEnabled: false,
      exportEnabled: false,
      deleteEnabled: false,
    });
    env[ORG.settings] = "/s";
    env[ORG.ingestion] = "/i";
    env[ORG.transfer] = "/t";
    env[ORG.export] = "/e";
    env[ORG.delete] = "/d";
    expect(organization.getOrganizationCapabilities()).toEqual({
      profileEnabled: true,
      settingsEnabled: true,
      ingestionEnabled: true,
      transferOwnershipEnabled: true,
      archiveEnabled: true,
      exportEnabled: true,
      deleteEnabled: true,
    });
  });

  it("reports endpoints independently when unavailable endpoints are allowed", () => {
    runtime.allowUnavailable = true;
    env[ORG.export] = "/e";
    expect(organization.getOrganizationCapabilities()).toEqual({
      profileEnabled: false,
      settingsEnabled: false,
      ingestionEnabled: false,
      transferOwnershipEnabled: false,
      archiveEnabled: false,
      exportEnabled: true,
      deleteEnabled: false,
    });
  });

  it("throws typed errors for each unconfigured endpoint", async () => {
    const cases: Array<[() => Promise<unknown>, string]> = [
      [() => organization.getOrganizationProfile(), "profileEnabled"],
      [() => organization.updateOrganizationProfile({}), "profileEnabled"],
      [() => organization.getOrganizationSettings(), "settingsEnabled"],
      [() => organization.updateOrganizationSettings({}), "settingsEnabled"],
      [() => organization.getIngestionDefaults(), "ingestionEnabled"],
      [() => organization.updateIngestionDefaults({}), "ingestionEnabled"],
      [() => organization.transferOwnership("u"), "transferOwnershipEnabled"],
      [() => organization.archiveOrganization(), "archiveEnabled"],
      [() => organization.exportOrganizationData(), "exportEnabled"],
      [() => organization.deleteOrganization(), "deleteEnabled"],
    ];
    for (const [fn, key] of cases) {
      const err = await fn().catch((e: unknown) => e);
      expect(organization.isOrganizationEndpointUnavailableError(err)).toBe(
        true,
      );
      expect((err as { endpointKey: string }).endpointKey).toBe(key);
    }
    expect(
      organization.isOrganizationEndpointUnavailableError(new Error()),
    ).toBe(false);
    expect(apiRequest).not.toHaveBeenCalled();
  });

  it("normalizes profile, settings and ingestion payloads", async () => {
    env[ORG.profile] = "/p";
    env[ORG.settings] = "/s";
    env[ORG.ingestion] = "/i";
    apiRequest.mockResolvedValue({
      id: " id1 ",
      name: "Acme",
      slug: "acme",
      primary_domain: "acme.test",
      domain_allowlist: ["a.test", 3],
      support_email: "s@acme.test",
      description: "  ",
      plan: "pro",
    });
    expect(await organization.getOrganizationProfile()).toEqual({
      id: "id1",
      name: "Acme",
      slug: "acme",
      primary_domain: "acme.test",
      domain_allowlist: ["a.test"],
      support_email: "s@acme.test",
      description: null,
      created_at: null,
      plan: "pro",
    });
    expect(last()).toEqual(["/p", { method: "GET", retry: false }]);
    apiRequest.mockResolvedValue("not-an-object");
    const emptyProfile = await organization.updateOrganizationProfile({
      name: "N",
    });
    expect(last()).toEqual([
      "/p",
      { method: "PATCH", json: { name: "N" }, retry: false },
    ]);
    expect(emptyProfile).toMatchObject({
      id: null,
      name: "",
      domain_allowlist: [],
    });
    apiRequest.mockResolvedValue({ domain_allowlist: "a.test, b.test ,," });
    expect(
      (await organization.getOrganizationProfile()).domain_allowlist,
    ).toEqual(["a.test", "b.test"]);
    apiRequest.mockResolvedValue({ domain_allowlist: "   " });
    expect(
      (await organization.getOrganizationProfile()).domain_allowlist,
    ).toEqual([]);

    apiRequest.mockResolvedValue({
      default_member_role: "viewer",
      invite_only: true,
      allowed_email_domains: "x.test",
      default_document_visibility: "public",
      default_collection: "c",
      retention_days: 30,
      source_download: "none",
      evaluation_access: true,
      agentic_access: true,
      mcp_access: true,
      analytics_enabled: false,
    });
    expect(await organization.getOrganizationSettings()).toEqual({
      default_member_role: "viewer",
      invite_only: true,
      allowed_email_domains: ["x.test"],
      default_document_visibility: "public",
      default_collection: "c",
      retention_days: 30,
      source_download: "none",
      evaluation_access: true,
      agentic_access: true,
      mcp_access: true,
      analytics_enabled: false,
    });
    apiRequest.mockResolvedValue({
      default_member_role: "owner",
      retention_days: -5,
      source_download: 3,
    });
    expect(
      await organization.updateOrganizationSettings({ invite_only: true }),
    ).toEqual({
      default_member_role: "member",
      invite_only: false,
      allowed_email_domains: [],
      default_document_visibility: "private",
      default_collection: null,
      retention_days: null,
      source_download: "admins",
      evaluation_access: false,
      agentic_access: false,
      mcp_access: false,
      analytics_enabled: true,
    });
    expect(last()).toEqual([
      "/s",
      { method: "PATCH", json: { invite_only: true }, retry: false },
    ]);

    apiRequest.mockResolvedValue({
      allowed_file_types: ["pdf"],
      max_upload_size_mb: 25,
      max_page_count: Number.POSITIVE_INFINITY,
      duplicate_handling: "replace",
      auto_index: false,
      reindex_policy: "manual",
      retry_policy: "three_times",
      default_metadata_tags: "a,b",
    });
    expect(await organization.getIngestionDefaults()).toEqual({
      allowed_file_types: ["pdf"],
      max_upload_size_mb: 25,
      max_page_count: null,
      duplicate_handling: "replace",
      auto_index: false,
      reindex_policy: "manual",
      retry_policy: "three_times",
      default_metadata_tags: ["a", "b"],
    });
    apiRequest.mockResolvedValue(null);
    expect(
      await organization.updateIngestionDefaults({ auto_index: true }),
    ).toEqual({
      allowed_file_types: [],
      max_upload_size_mb: null,
      max_page_count: null,
      duplicate_handling: "skip",
      auto_index: true,
      reindex_policy: "on_update",
      retry_policy: "once",
      default_metadata_tags: [],
    });
    expect(last()).toEqual([
      "/i",
      { method: "PATCH", json: { auto_index: true }, retry: false },
    ]);
  });

  it("runs ownership, archive, export and delete commands", async () => {
    env[ORG.transfer] = "/t";
    env[ORG.archive] = "/a";
    env[ORG.export] = "/e";
    env[ORG.delete] = "/d";
    await organization.transferOwnership("u1");
    expect(last()).toEqual([
      "/t",
      { method: "POST", json: { to_user_id: "u1" }, retry: false },
    ]);
    await organization.archiveOrganization();
    expect(last()).toEqual(["/a", { method: "POST", retry: false }]);
    apiRequest.mockResolvedValue({ download_url: " https://x.test/f " });
    expect(await organization.exportOrganizationData()).toEqual({
      download_url: "https://x.test/f",
    });
    expect(last()).toEqual(["/e", { method: "POST", retry: false }]);
    apiRequest.mockResolvedValue([]);
    expect(await organization.exportOrganizationData()).toEqual({
      download_url: null,
    });
    await organization.deleteOrganization();
    expect(last()).toEqual(["/d", { method: "DELETE", retry: false }]);
  });
});

describe("profile client", () => {
  const P = {
    me: "NEXT_PUBLIC_PROFILE_ME_URL",
    prefs: "NEXT_PUBLIC_PROFILE_PREFERENCES_URL",
    signOut: "NEXT_PUBLIC_PROFILE_SIGN_OUT_ALL_URL",
    del: "NEXT_PUBLIC_PROFILE_DELETE_ACCOUNT_URL",
    avatar: "NEXT_PUBLIC_PROFILE_AVATAR_URL",
    password: "NEXT_PUBLIC_SECURITY_CHANGE_PASSWORD_URL",
  };

  it("reports capabilities from configured URLs", () => {
    expect(Object.values(profile.getProfileCapabilities())).toEqual([
      false,
      false,
      false,
      false,
      false,
      false,
    ]);
    env[P.me] = "/me";
    env[P.avatar] = "  ";
    env[P.password] = "/pw";
    expect(profile.getProfileCapabilities()).toEqual({
      meEnabled: true,
      preferencesEnabled: false,
      signOutAllDevicesEnabled: false,
      deleteAccountEnabled: false,
      avatarEnabled: false,
      changePasswordEnabled: true,
    });
  });

  it("throws typed errors for unconfigured endpoints", async () => {
    const cases: Array<[() => Promise<unknown>, string]> = [
      [() => profile.getMe(), "meEnabled"],
      [() => profile.updateMe({ name: "x" }), "meEnabled"],
      [() => profile.getMyPreferences(), "preferencesEnabled"],
      [() => profile.updateMyPreferences({}), "preferencesEnabled"],
      [() => profile.signOutAllDevices(), "signOutAllDevicesEnabled"],
      [() => profile.deletePersonalAccount(), "deleteAccountEnabled"],
      [() => profile.uploadAvatar(new File(["x"], "a.png")), "avatarEnabled"],
      [() => profile.removeAvatar(), "avatarEnabled"],
      [() => profile.changePassword("a", "b", "b"), "changePasswordEnabled"],
    ];
    for (const [fn, key] of cases) {
      const err = await fn().catch((e: unknown) => e);
      expect(profile.isProfileEndpointUnavailableError(err)).toBe(true);
      expect((err as { endpointKey: string }).endpointKey).toBe(key);
    }
    expect(profile.isProfileEndpointUnavailableError(null)).toBe(false);
    expect(apiRequest).not.toHaveBeenCalled();
  });

  it("normalizes user profiles with fallbacks", async () => {
    env[P.me] = "/me";
    apiRequest.mockResolvedValue({
      id: "u1",
      email: "a@b.test",
      name: "Ann",
      avatar_url: " http://a/b.png ",
      created_at: " 2026-01-01 ",
    });
    expect(await profile.getMe()).toEqual({
      id: "u1",
      email: "a@b.test",
      name: "Ann",
      avatarUrl: "http://a/b.png",
      createdAt: "2026-01-01",
    });
    expect(last()).toEqual(["/me", { method: "GET", retry: false }]);
    apiRequest.mockResolvedValue({
      id: "u1",
      email: "a@b.test",
      avatarUrl: " http://c/d.png ",
    });
    expect(await profile.updateMe({ name: "Zed" })).toEqual({
      id: "u1",
      email: "a@b.test",
      name: "a@b.test",
      avatarUrl: "http://c/d.png",
      createdAt: null,
    });
    expect(last()).toEqual([
      "/me",
      { method: "PATCH", json: { name: "Zed" }, retry: false },
    ]);
    apiRequest.mockResolvedValue({ email: "a@b.test", avatar_url: "  " });
    expect((await profile.getMe()).avatarUrl).toBeNull();
    apiRequest.mockResolvedValue({ email: "a@b.test", name: "n" });
    expect((await profile.getMe()).avatarUrl).toBeNull();
    apiRequest.mockResolvedValue("junk");
    await expect(profile.getMe()).rejects.toThrow();
  });

  it("normalizes and maps preferences", async () => {
    env[P.prefs] = "/prefs";
    apiRequest.mockResolvedValue({
      language: "de",
      timezone: "UTC",
      date_format: "dd.MM",
      theme: "dark",
      landing_page: "/chat",
      keyboard_shortcut_hints: true,
      email_notifications: false,
      digest_frequency: "weekly",
    });
    expect(await profile.getMyPreferences()).toEqual({
      language: "de",
      timezone: "UTC",
      dateFormat: "dd.MM",
      theme: "dark",
      landingPage: "/chat",
      keyboardShortcutHints: true,
      emailNotifications: false,
      digestFrequency: "weekly",
    });
    apiRequest.mockResolvedValue({
      dateFormat: "MM/dd",
      landingPage: "/docs",
      keyboardShortcutHints: false,
      emailNotifications: true,
      digestFrequency: "daily",
    });
    expect(
      await profile.updateMyPreferences({
        language: "en",
        timezone: "UTC",
        dateFormat: "yyyy",
        theme: "light",
        landingPage: "/chat",
        keyboardShortcutHints: false,
        emailNotifications: true,
        digestFrequency: "never",
      }),
    ).toEqual({
      dateFormat: "MM/dd",
      landingPage: "/docs",
      keyboardShortcutHints: false,
      emailNotifications: true,
      digestFrequency: "daily",
    });
    expect(last()).toEqual([
      "/prefs",
      {
        method: "PATCH",
        json: {
          language: "en",
          timezone: "UTC",
          date_format: "yyyy",
          theme: "light",
          landing_page: "/chat",
          keyboard_shortcut_hints: false,
          email_notifications: true,
          digest_frequency: "never",
        },
        retry: false,
      },
    ]);
    await profile.updateMyPreferences({});
    expect(last()[1]).toMatchObject({ json: {} });
    apiRequest.mockResolvedValue({ theme: "neon" });
    expect(await profile.getMyPreferences()).toEqual({});
    apiRequest.mockResolvedValue(undefined);
    expect(await profile.getMyPreferences()).toEqual({});
  });

  it("runs account, avatar and password commands", async () => {
    env[P.signOut] = "/so";
    env[P.del] = "/del";
    env[P.avatar] = "/av";
    env[P.password] = "/pw";
    await profile.signOutAllDevices();
    expect(last()).toEqual(["/so", { method: "POST", retry: false }]);
    await profile.deletePersonalAccount();
    expect(last()).toEqual(["/del", { method: "DELETE", retry: false }]);
    apiRequest.mockResolvedValue({ id: "u", email: "a@b.test", name: "A" });
    const file = new File(["x"], "a.png", { type: "image/png" });
    const user = await profile.uploadAvatar(file);
    expect(user.id).toBe("u");
    const [path, opts] = last() as [string, { body: FormData; method: string }];
    expect(path).toBe("/av");
    expect(opts.method).toBe("POST");
    expect(opts.body.get("file")).toBeInstanceOf(File);
    await profile.removeAvatar();
    expect(last()).toEqual(["/av", { method: "DELETE", retry: false }]);
    await profile.changePassword("old", "new", "new");
    expect(last()).toEqual([
      "/pw",
      {
        method: "POST",
        json: {
          current_password: "old",
          new_password: "new",
          confirm_new_password: "new",
        },
        retry: false,
      },
    ]);
  });
});

describe("permissions client (grants and denies)", () => {
  it("normalizes resource access lists and builds queries", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          id: "g1",
          organization_id: "o",
          user_id: "u",
          role_name: "r",
          principal_type: "user",
          principal_value: "pv",
          resource_type: "document",
          resource_id: "d",
          action: "read",
          status: "active",
          expires_at: "e",
          reason: "why",
          created_by_user_id: "cb",
          created_at: "c",
          updated_at: "u2",
        },
        null,
      ],
      total: 2,
      page: 3,
      page_size: 5,
    });
    const out = await permissions.listResourceGrants({
      resource_type: "document",
      status: "active",
      page: 3,
      page_size: 5,
    });
    expect(last()[0]).toBe(
      "/admin/permissions/resource-grants?resource_type=document&status=active&page=3&page_size=5",
    );
    expect(out).toMatchObject({ total: 2, page: 3, page_size: 5 });
    expect(out.items[0]).toMatchObject({
      id: "g1",
      user_id: "u",
      role_name: "r",
      principal_type: "user",
      principal_value: "pv",
      resource_id: "d",
      action: "read",
      expires_at: "e",
      reason: "why",
      created_by_user_id: "cb",
      updated_at: "u2",
    });
    expect(out.items[1]).toMatchObject({
      id: "",
      user_id: null,
      role_name: null,
      resource_id: null,
      expires_at: null,
      reason: null,
      created_by_user_id: null,
    });
  });

  it("uses defaults for empty grant and deny payloads", async () => {
    apiRequest.mockResolvedValue(null);
    expect(await permissions.listResourceGrants()).toEqual({
      items: [],
      total: 0,
      page: 1,
      page_size: 50,
    });
    expect(last()[0]).toBe("/admin/permissions/resource-grants");
    expect(await permissions.listResourceDenies()).toEqual({
      items: [],
      total: 0,
      page: 1,
      page_size: 50,
    });
    expect(last()[0]).toBe("/admin/permissions/resource-denies");
    apiRequest.mockResolvedValue({
      items: [{ id: "d1" }],
      total: 1,
      page: 2,
      page_size: 9,
    });
    const denies = await permissions.listResourceDenies({
      resource_type: "collection",
      status: "revoked",
      page: 2,
      page_size: 9,
    });
    expect(last()[0]).toBe(
      "/admin/permissions/resource-denies?resource_type=collection&status=revoked&page=2&page_size=9",
    );
    expect(denies).toMatchObject({ total: 1, page: 2, page_size: 9 });
    expect(denies.items[0].id).toBe("d1");
  });

  it("falls back to an empty description in the role matrix", async () => {
    apiRequest.mockResolvedValue({
      roles: [{ role: "r", description: "desc" }, { role: "q" }],
    });
    const out = await permissions.getRoleMatrix();
    expect(out.roles.map((r) => r.description)).toEqual(["desc", ""]);
  });
});

describe("permissions-access client", () => {
  const query = {
    from: "a",
    to: "b",
    role: "admin",
    access_source: "grant",
    resource_type: "document",
    conflict_status: "open",
    search: "x",
    page: 2,
    page_size: 10,
  };

  it("sends the full query and validates responses", async () => {
    apiRequest.mockResolvedValue({
      total_users: 1,
      admin_users: 1,
      external_users: 0,
      external_users_is_heuristic: true,
      broad_access_users: 0,
      permission_conflicts_open: 0,
      orphaned_grants: 0,
      expired_active_grants: 0,
      connector_acl_mismatches: 0,
      resources_without_owner: 0,
      unauthorized_access_attempts: 0,
      generated_at: "t",
    });
    const summary = await access.getPermissionsAccessSummary(query);
    expect(summary.total_users).toBe(1);
    expect(last()).toEqual([
      "/admin/permissions-access/summary",
      { method: "GET", query, retry: false },
    ]);
    await access.getPermissionsAccessSummary();
    expect(last()[1]).toMatchObject({
      query: { from: undefined, page: undefined },
    });

    apiRequest.mockResolvedValue({
      users_by_role: [{ role: "admin", count: 1 }],
      access_distribution: [],
      conflicts_by_resource_type: [],
      broad_access_users: [],
      failed_access_attempts: [{ date: "d", count: 2 }],
      generated_at: "t",
    });
    const charts = await access.getPermissionsAccessCharts(query);
    expect(charts.failed_access_attempts[0].count).toBe(2);
    expect(last()[0]).toBe("/admin/permissions-access/charts");
    await access.getPermissionsAccessCharts();

    apiRequest.mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 50,
    });
    expect((await access.listPermissionsAccessRows(query)).total).toBe(0);
    expect(last()[0]).toBe("/admin/permissions-access/rows");
    await access.listPermissionsAccessRows();

    apiRequest.mockResolvedValue({ bad: true });
    await expect(access.getPermissionsAccessSummary()).rejects.toThrow();
    await expect(access.getPermissionsAccessCharts()).rejects.toThrow();
    await expect(access.listPermissionsAccessRows()).rejects.toThrow();
  });

  it("exports the report as a blob", async () => {
    await access.exportPermissionsAccessReport(query);
    expect(last()).toEqual([
      "/admin/permissions-access/export",
      { method: "GET", query, responseType: "blob", retry: false },
    ]);
    await access.exportPermissionsAccessReport();
    expect(last()[1]).toMatchObject({ responseType: "blob" });
  });
});

describe("pipeline client", () => {
  it("covers steps, run graph, resolve and node detail", async () => {
    await pipeline.fetchPipelineSteps({ token: "t" });
    expect(last()).toEqual([
      "/pipeline/steps",
      { token: "t", retry: { maxRetries: 1 } },
    ]);
    await pipeline.fetchPipelineSteps();
    expect(last()[1]).toEqual({ retry: { maxRetries: 1 } });
    await pipeline.fetchPipelineRunGraph("r/1", { organizationId: "o" });
    expect(last()).toEqual(["/pipeline/runs/r%2F1", { organizationId: "o" }]);
    await pipeline.fetchPipelineRunGraph("r1");
    expect(last()[1]).toEqual({});
    await pipeline.resolvePipelineRun(
      {
        run_type: "ingest",
        document_id: "d",
        chat_message_id: "m",
        evaluation_run_id: "e",
      },
      { token: "t" },
    );
    expect(last()).toEqual([
      "/pipeline/runs/resolve",
      {
        token: "t",
        query: {
          run_type: "ingest",
          document_id: "d",
          chat_message_id: "m",
          evaluation_run_id: "e",
        },
      },
    ]);
    await pipeline.resolvePipelineRun({
      run_type: null,
      document_id: null,
      chat_message_id: null,
      evaluation_run_id: null,
    });
    expect(last()[1]).toEqual({
      query: {
        run_type: undefined,
        document_id: undefined,
        chat_message_id: undefined,
        evaluation_run_id: undefined,
      },
    });
    await pipeline.fetchPipelineNodeDetail("r/1", "n/1", { token: "t" });
    expect(last()).toEqual([
      "/pipeline/runs/r%2F1/nodes/n%2F1",
      { token: "t" },
    ]);
    await pipeline.fetchPipelineNodeDetail("r1", "n1");
    expect(last()[1]).toEqual({});
  });
});

describe("prompt-templates client", () => {
  const uuid = "11111111-1111-4111-8111-111111111111";
  const version = {
    version_id: uuid,
    prompt_template_id: uuid,
    template_key: "answer_generation",
    version_number: 2,
    state: "draft",
    is_active: false,
    content: "c",
    variables: [],
    variable_schema: {},
    preview_context: {},
    change_note: null,
    source_version_number: null,
    created_by_id: null,
    reviewed_by_id: null,
    published_by_id: null,
    reviewed_at: null,
    published_at: null,
    created_at: "c",
    updated_at: "u",
  };
  const template = {
    prompt_template_id: uuid,
    organization_id: uuid,
    template_key: "answer_generation",
    name: "n",
    description: null,
    category: "c",
    latest_version_number: 2,
    active_version_number: null,
    active_version_id: null,
    active_state: null,
    active_published_at: null,
    eval_run_count: 0,
    created_by_id: null,
    updated_by_id: null,
    created_at: "c",
    updated_at: "u",
  };

  it("lists and reads templates through the schemas", async () => {
    apiRequest.mockResolvedValue({
      items: [template],
      total: 1,
      limit: 10,
      offset: 0,
    });
    const list = await promptTemplates.listPromptTemplates({ limit: 10 });
    expect(list.items[0].name).toBe("n");
    expect(last()).toEqual([
      "/prompt-templates",
      { query: { limit: 10, offset: undefined } },
    ]);
    await promptTemplates.listPromptTemplates();
    apiRequest.mockResolvedValue({
      template,
      active_version: null,
      versions: {
        prompt_template_id: uuid,
        template_key: "answer_generation",
        items: [version],
        total: 1,
      },
      eval_results: null,
    });
    const detail = await promptTemplates.getPromptTemplate("answer_generation");
    expect(detail.versions.items).toHaveLength(1);
    expect(last()[0]).toBe("/prompt-templates/answer_generation");
    apiRequest.mockResolvedValue({ nope: 1 });
    await expect(
      promptTemplates.getPromptTemplate("answer_generation"),
    ).rejects.toThrow();
  });

  it("validates and sends version commands", async () => {
    apiRequest.mockResolvedValue(version);
    const draft = await promptTemplates.createPromptTemplateDraft(
      "summarization",
      { change_note: "  note " },
    );
    expect(draft.version_number).toBe(2);
    expect(last()).toEqual([
      "/prompt-templates/summarization/drafts",
      { method: "POST", json: { change_note: "note" } },
    ]);
    await promptTemplates.updatePromptTemplateVersion("summarization", 2, {
      content: "new",
    });
    expect(last()).toEqual([
      "/prompt-templates/summarization/versions/2",
      { method: "PATCH", json: { content: "new" } },
    ]);
    await expect(
      promptTemplates.updatePromptTemplateVersion("summarization", 2, {
        content: "",
      }),
    ).rejects.toThrow();
    await promptTemplates.submitPromptTemplateVersionForReview(
      "summarization",
      2,
    );
    expect(last()).toEqual([
      "/prompt-templates/summarization/versions/2/submit-review",
      { method: "POST" },
    ]);
    await promptTemplates.publishPromptTemplateVersion("summarization", 2, {
      change_note: "go",
    });
    expect(last()).toEqual([
      "/prompt-templates/summarization/versions/2/publish",
      { method: "POST", json: { change_note: "go" } },
    ]);
    await promptTemplates.rollbackPromptTemplate("summarization", {
      version_number: 1,
    });
    expect(last()).toEqual([
      "/prompt-templates/summarization/rollback",
      { method: "POST", json: { version_number: 1 } },
    ]);
    apiRequest.mockClear();
    await expect(
      promptTemplates.rollbackPromptTemplate("summarization", {
        version_number: 0,
      }),
    ).rejects.toThrow();
    expect(apiRequest).not.toHaveBeenCalled();
  });

  it("previews and lists eval results", async () => {
    apiRequest.mockResolvedValue({
      template_key: "comparison",
      version_number: null,
      rendered_prompt: "hello",
      context: {},
    });
    const preview = await promptTemplates.previewPromptTemplate("comparison", {
      content: "x",
    });
    expect(preview.rendered_prompt).toBe("hello");
    expect(last()).toEqual([
      "/prompt-templates/comparison/preview",
      { method: "POST", json: { content: "x", context: {} } },
    ]);
    apiRequest.mockResolvedValue({
      prompt_template_id: uuid,
      template_key: "comparison",
      version_number: 3,
      items: [],
      total: 0,
      limit: 5,
      offset: 0,
    });
    const results = await promptTemplates.listPromptTemplateEvalResults(
      "comparison",
      3,
      { limit: 5 },
    );
    expect(results.total).toBe(0);
    expect(last()).toEqual([
      "/prompt-templates/comparison/versions/3/eval-results",
      { query: { limit: 5, offset: undefined } },
    ]);
    await promptTemplates.listPromptTemplateEvalResults("comparison", 3);
  });
});

describe("quality gates and query analytics clients", () => {
  it("covers all quality gate endpoints", async () => {
    await qualityGates.listQualityGates({ limit: 1, offset: 2 });
    expect(last()).toEqual([
      "/quality-gates",
      { query: { limit: 1, offset: 2 } },
    ]);
    await qualityGates.listQualityGates();
    expect(last()[1]).toEqual({
      query: { limit: undefined, offset: undefined },
    });
    await qualityGates.createQualityGate({ name: "g" } as never);
    expect(last()).toEqual([
      "/quality-gates",
      { method: "POST", json: { name: "g" } },
    ]);
    await qualityGates.getQualityGate("g/1");
    expect(last()[0]).toBe("/quality-gates/g%2F1");
    await qualityGates.updateQualityGate("g/1", { name: "h" } as never);
    expect(last()).toEqual([
      "/quality-gates/g%2F1",
      { method: "PATCH", json: { name: "h" } },
    ]);
    await qualityGates.deleteQualityGate("g/1");
    expect(last()).toEqual(["/quality-gates/g%2F1", { method: "DELETE" }]);
    await qualityGates.triggerQualityGateRun("g/1", { run: 1 } as never);
    expect(last()).toEqual([
      "/quality-gates/g%2F1/runs",
      { method: "POST", json: { run: 1 } },
    ]);
    await qualityGates.listQualityGateRuns("g/1", { limit: 3, offset: 4 });
    expect(last()).toEqual([
      "/quality-gates/g%2F1/runs",
      { query: { limit: 3, offset: 4 } },
    ]);
    await qualityGates.listQualityGateRuns("g/1");
    expect(last()[1]).toEqual({
      query: { limit: undefined, offset: undefined },
    });
    await qualityGates.getQualityGateRun("r/1");
    expect(last()[0]).toBe("/quality-gates/runs/r%2F1");
    await qualityGates.getQualityGateReport("r/1");
    expect(last()[0]).toBe("/quality-gates/runs/r%2F1/report");
    await qualityGates.overrideQualityGateRun("r/1", { reason: "x" } as never);
    expect(last()).toEqual([
      "/quality-gates/runs/r%2F1/override",
      { method: "POST", json: { reason: "x" } },
    ]);
  });

  it("builds query analytics export URLs", () => {
    expect(queryAnalytics.buildQueryAnalyticsExportUrl()).toBe(
      "/api/admin/query-analytics/export",
    );
    expect(
      queryAnalytics.buildQueryAnalyticsExportUrl({ from: "a", to: "b" }),
    ).toBe("/api/admin/query-analytics/export?from=a&to=b");
    expect(queryAnalytics.buildQueryAnalyticsExportUrl({ to: "b" })).toBe(
      "/api/admin/query-analytics/export?to=b",
    );
  });
});
