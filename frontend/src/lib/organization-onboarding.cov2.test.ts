import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const request = vi.hoisted(() => ({ apiRequest: vi.fn() }));
vi.mock("@/lib/api/request", () => request);

import { ApiClientError } from "@/lib/api/errors";
import {
  clearOnboardingDraft,
  completeOrganizationOnboarding,
  createDefaultOnboardingValues,
  loadOrganizationOnboardingDraft,
  OrganizationOnboardingError,
  organizationOnboardingSchema,
  parseDomainAllowlist,
  persistOrganizationOnboardingDraft,
  type OrganizationOnboardingFormValues,
} from "@/lib/organization-onboarding";

const DRAFT_KEY = "rudix.organization-onboarding.v1";
const RESUME = "NEXT_PUBLIC_ORGANIZATION_ONBOARDING_RESUME_URL";
const SAVE = "NEXT_PUBLIC_ORGANIZATION_ONBOARDING_SAVE_URL";
const COMPLETE = "NEXT_PUBLIC_ORGANIZATION_ONBOARDING_COMPLETE_URL";
const FALLBACK = "NEXT_PUBLIC_ORGANIZATION_ONBOARDING_LOCAL_FALLBACK";

function values(
  overrides: Partial<OrganizationOnboardingFormValues> = {},
): OrganizationOnboardingFormValues {
  return {
    ...createDefaultOnboardingValues(),
    workspaceName: "  Acme Corp!  ",
    ...overrides,
  };
}

function apiError(status: number, code = "x") {
  return new ApiClientError({
    status,
    code,
    message: "m",
    details: null,
    requestId: null,
    userMessage: "u",
    actionMessage: "a",
    retryable: false,
  });
}

beforeEach(() => {
  request.apiRequest.mockReset();
  window.localStorage.clear();
  for (const key of [RESUME, SAVE, COMPLETE, FALLBACK]) {
    vi.stubEnv(key, "");
    delete process.env[key];
  }
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("organizationOnboardingSchema", () => {
  it("accepts a valid form and defaults optional fields", () => {
    const parsed = organizationOnboardingSchema.parse({
      workspaceName: " Acme ",
      defaultAccessRole: "viewer",
      allowSelfServeJoin: false,
      invites: [],
    });
    expect(parsed.workspaceName).toBe("Acme");
    expect(parsed.domainAllowlistText).toBeUndefined();
  });

  it("validates name length, domains and invite emails", () => {
    const result = organizationOnboardingSchema.safeParse(
      values({
        workspaceName: "A",
        domainAllowlistText: "good.com, bad_domain, GOOD.com\nlocalhost",
        invites: [
          { email: "", role: "member" },
          { email: "not-an-email", role: "member" },
          { email: "Dup@x.test", role: "admin" },
          { email: "dup@X.test", role: "viewer" },
          { email: "unique@x.test", role: "member" },
        ],
      }),
    );
    expect(result.success).toBe(false);
    const messages = result.success
      ? []
      : result.error.issues.map((i) => `${i.path.join(".")}: ${i.message}`);
    expect(messages).toEqual(
      expect.arrayContaining([
        "workspaceName: Workspace name must be at least 2 characters",
        "domainAllowlistText: Invalid domain in allowlist: bad_domain",
        "domainAllowlistText: Invalid domain in allowlist: localhost",
        "invites.1.email: Enter a valid invite email",
        "invites.3.email: Duplicate invite email",
      ]),
    );
    expect(messages).toHaveLength(5);
  });

  it("caps invites at 20 and the name at 80 characters", () => {
    const tooMany = Array.from({ length: 21 }, (_, i) => ({
      email: `u${i}@x.test`,
      role: "member" as const,
    }));
    const result = organizationOnboardingSchema.safeParse(
      values({ workspaceName: "x".repeat(81), invites: tooMany }),
    );
    const messages = result.success
      ? []
      : result.error.issues.map((i) => i.message);
    expect(messages).toEqual(
      expect.arrayContaining([
        "Workspace name must be 80 characters or fewer",
        "You can add up to 20 invites",
      ]),
    );
  });

  it("dedupes and lowercases domain allowlists", () => {
    expect(parseDomainAllowlist(" A.com,b.com\n\n a.COM ,")).toEqual([
      "a.com",
      "b.com",
    ]);
    expect(parseDomainAllowlist("")).toEqual([]);
  });
});

describe("loadOrganizationOnboardingDraft", () => {
  it("returns null with no remote URL and no stored draft", async () => {
    await expect(loadOrganizationOnboardingDraft()).resolves.toBeNull();
    window.localStorage.setItem(DRAFT_KEY, "{bad");
    await expect(loadOrganizationOnboardingDraft()).resolves.toBeNull();
  });

  it("restores a stored draft with sanitized roles", async () => {
    window.localStorage.setItem(
      DRAFT_KEY,
      JSON.stringify({
        workspace_name: " Acme ",
        domain_allowlist: ["a.com", "b.com"],
        default_access_role: "viewer",
        allow_self_serve_join: false,
        invites: [
          { email: "a@x.test", role: "ADMIN" },
          { email: "b@x.test", role: "root" },
        ],
      }),
    );
    await expect(loadOrganizationOnboardingDraft()).resolves.toEqual({
      workspaceName: "Acme",
      domainAllowlistText: "a.com\nb.com",
      defaultAccessRole: "viewer",
      allowSelfServeJoin: false,
      invites: [
        { email: "a@x.test", role: "admin" },
        { email: "b@x.test", role: "member" },
      ],
    });
  });

  it("applies defaults for a sparse stored draft", async () => {
    window.localStorage.setItem(
      DRAFT_KEY,
      JSON.stringify({ workspace_name: "W" }),
    );
    await expect(loadOrganizationOnboardingDraft()).resolves.toEqual({
      workspaceName: "W",
      domainAllowlistText: "",
      defaultAccessRole: "member",
      allowSelfServeJoin: true,
      invites: [],
    });
  });

  it("uses the remote resume URL and treats an empty draft as none", async () => {
    vi.stubEnv(RESUME, " /onboarding/resume ");
    request.apiRequest.mockResolvedValueOnce({});
    await expect(loadOrganizationOnboardingDraft()).resolves.toBeNull();
    expect(request.apiRequest).toHaveBeenCalledWith("/onboarding/resume", {
      method: "GET",
      retry: false,
    });
    request.apiRequest.mockResolvedValueOnce({
      workspace_name: "Remote",
      invites: [{ email: "r@x.test", role: "viewer" }],
    });
    await expect(loadOrganizationOnboardingDraft()).resolves.toMatchObject({
      workspaceName: "Remote",
      invites: [{ email: "r@x.test", role: "viewer" }],
    });
    request.apiRequest.mockResolvedValueOnce({ domain_allowlist: ["x.com"] });
    await expect(loadOrganizationOnboardingDraft()).resolves.toMatchObject({
      domainAllowlistText: "x.com",
    });
  });

  it("maps remote failures to safe onboarding errors", async () => {
    vi.stubEnv(RESUME, "/r");
    request.apiRequest.mockRejectedValue(apiError(503));
    await expect(loadOrganizationOnboardingDraft()).rejects.toMatchObject({
      kind: "network_failure",
    });
  });

  it("does not read storage during SSR", async () => {
    window.localStorage.setItem(
      DRAFT_KEY,
      JSON.stringify({ workspace_name: "W" }),
    );
    vi.stubGlobal("window", undefined);
    await expect(loadOrganizationOnboardingDraft()).resolves.toBeNull();
  });
});

describe("persistOrganizationOnboardingDraft", () => {
  it("saves a normalized draft locally when no save URL is set", async () => {
    await persistOrganizationOnboardingDraft(
      values({
        domainAllowlistText: "B.com\na.com",
        defaultAccessRole: "viewer",
        allowSelfServeJoin: false,
        invites: [
          { email: " A@x.test ", role: "admin" },
          { email: "B@X.test", role: "viewer" },
          { email: "  ", role: "member" },
        ],
      }),
    );
    expect(JSON.parse(window.localStorage.getItem(DRAFT_KEY) ?? "{}")).toEqual({
      workspace_name: "Acme Corp!",
      domain_allowlist: ["b.com", "a.com"],
      default_access_role: "viewer",
      allow_self_serve_join: false,
      invites: [
        { email: "a@x.test", role: "admin" },
        { email: "b@x.test", role: "viewer" },
      ],
    });
    expect(request.apiRequest).not.toHaveBeenCalled();
  });

  it("treats a missing allowlist as empty and a blank URL as unset", async () => {
    vi.stubEnv(SAVE, "   ");
    await persistOrganizationOnboardingDraft(
      values({ domainAllowlistText: undefined }),
    );
    expect(
      JSON.parse(window.localStorage.getItem(DRAFT_KEY) ?? "{}")
        .domain_allowlist,
    ).toEqual([]);
    expect(request.apiRequest).not.toHaveBeenCalled();
  });

  it("posts the draft to the save URL", async () => {
    vi.stubEnv(SAVE, "/onboarding/save");
    request.apiRequest.mockResolvedValue({});
    await persistOrganizationOnboardingDraft(values());
    expect(request.apiRequest).toHaveBeenCalledWith(
      "/onboarding/save",
      expect.objectContaining({
        method: "POST",
        retry: false,
        json: expect.objectContaining({ workspace_name: "Acme Corp!" }),
      }),
    );
  });

  it.each([
    ["conflict status", apiError(409), "workspace_conflict"],
    ["conflict code", apiError(500, "workspace_exists"), "workspace_conflict"],
    ["invalid domain status", apiError(422), "invalid_domain"],
    ["invalid domain code", apiError(500, "invalid_domain"), "invalid_domain"],
    ["bad request", apiError(400), "invite_failure"],
    ["invite code", apiError(500, "invite_invalid"), "invite_failure"],
    ["offline", apiError(0), "network_failure"],
    ["unavailable", apiError(503), "network_failure"],
    ["other API error", apiError(500), "unknown"],
    ["plain error", new Error("x"), "unknown"],
  ])("maps a %s to %s", async (_name, error, kind) => {
    vi.stubEnv(SAVE, "/s");
    request.apiRequest.mockRejectedValue(error);
    await expect(
      persistOrganizationOnboardingDraft(values()),
    ).rejects.toMatchObject({
      kind,
    });
  });

  it("rejects invalid values before any I/O", async () => {
    vi.stubEnv(SAVE, "/s");
    await expect(
      persistOrganizationOnboardingDraft(values({ workspaceName: "A" })),
    ).rejects.toThrow();
    expect(window.localStorage.getItem(DRAFT_KEY)).toBeNull();
    expect(request.apiRequest).not.toHaveBeenCalled();
  });

  it("skips storage during SSR", async () => {
    vi.stubGlobal("window", undefined);
    await expect(
      persistOrganizationOnboardingDraft(values()),
    ).resolves.toBeUndefined();
  });
});

describe("completeOrganizationOnboarding", () => {
  it("creates a local workspace with a derived id outside production", async () => {
    window.localStorage.setItem(DRAFT_KEY, "{}");
    await expect(completeOrganizationOnboarding(values())).resolves.toEqual({
      organizationId: "org-acme-corp",
      organizationName: "Acme Corp!",
      role: "admin",
    });
    expect(window.localStorage.getItem(DRAFT_KEY)).toBeNull();
  });

  it("falls back to org-rudix when the name has no slug characters", async () => {
    await expect(
      completeOrganizationOnboarding(values({ workspaceName: "!!" })),
    ).resolves.toMatchObject({ organizationId: "org-rudix" });
    const long = await completeOrganizationOnboarding(
      values({ workspaceName: "a".repeat(60) }),
    );
    expect(long.organizationId).toBe(`org-${"a".repeat(40)}`);
  });

  it("refuses in production without a completion URL or fallback", async () => {
    vi.stubEnv("NODE_ENV", "production");
    await expect(
      completeOrganizationOnboarding(values()),
    ).rejects.toMatchObject({
      kind: "not_configured",
    });
    vi.stubEnv(FALLBACK, "true");
    await expect(
      completeOrganizationOnboarding(values()),
    ).resolves.toMatchObject({
      role: "admin",
    });
  });

  it("uses the server response when a completion URL is set", async () => {
    vi.stubEnv(COMPLETE, "/onboarding/complete");
    window.localStorage.setItem(DRAFT_KEY, "{}");
    request.apiRequest.mockResolvedValueOnce({
      organization_id: " org-1 ",
      organization_name: " Server Name ",
      role: " Viewer ",
    });
    await expect(completeOrganizationOnboarding(values())).resolves.toEqual({
      organizationId: "org-1",
      organizationName: "Server Name",
      role: "viewer",
    });
    expect(window.localStorage.getItem(DRAFT_KEY)).toBeNull();

    request.apiRequest.mockResolvedValueOnce({ role: "superuser" });
    await expect(completeOrganizationOnboarding(values())).resolves.toEqual({
      organizationId: "org-acme-corp",
      organizationName: "Acme Corp!",
      role: "admin",
    });
    request.apiRequest.mockResolvedValueOnce({ role: "owner" });
    await expect(
      completeOrganizationOnboarding(values()),
    ).resolves.toMatchObject({ role: "owner" });
  });

  it("surfaces completion failures as onboarding errors and keeps the draft", async () => {
    vi.stubEnv(COMPLETE, "/c");
    window.localStorage.setItem(DRAFT_KEY, "{}");
    request.apiRequest.mockRejectedValue(apiError(409));
    const error = await completeOrganizationOnboarding(values()).catch(
      (e) => e,
    );
    expect(error).toBeInstanceOf(OrganizationOnboardingError);
    expect(error).toMatchObject({
      kind: "workspace_conflict",
      safeMessage: "Workspace name is already in use. Choose another name.",
    });
    expect(window.localStorage.getItem(DRAFT_KEY)).toBe("{}");
  });

  it("rethrows an existing onboarding error unchanged", async () => {
    vi.stubEnv(COMPLETE, "/c");
    const original = new OrganizationOnboardingError("not_configured", "x");
    request.apiRequest.mockRejectedValue(original);
    await expect(completeOrganizationOnboarding(values())).rejects.toBe(
      original,
    );
  });

  it("clears the stored draft on demand and during SSR safely", () => {
    window.localStorage.setItem(DRAFT_KEY, "{}");
    clearOnboardingDraft();
    expect(window.localStorage.getItem(DRAFT_KEY)).toBeNull();
    vi.stubGlobal("window", undefined);
    expect(() => clearOnboardingDraft()).not.toThrow();
  });
});
