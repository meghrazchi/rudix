import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const request = vi.hoisted(() => ({ apiRequest: vi.fn() }));
const sso = vi.hoisted(() => ({ discoverSSO: vi.fn() }));
vi.mock("@/lib/api/request", () => request);
vi.mock("@/lib/api/sso", () => sso);

import { ApiClientError } from "@/lib/api/errors";
import {
  discoverSSOForEmail,
  FORGOT_PASSWORD_PATH,
  getAuthClientConfig,
  getForgotPasswordHref,
  getLoginProviderLabel,
  getSsoStartHref,
  LoginFlowError,
  responseToSession,
  sessionFromMfaResponse,
  startLogin,
  startLoginSession,
} from "@/lib/auth-login";
import { APP_ROLES } from "@/lib/auth-session";

const ENV_KEYS = [
  "NEXT_PUBLIC_AUTH_PROVIDER",
  "NEXT_PUBLIC_AUTH_LOGIN_URL",
  "NEXT_PUBLIC_AUTH_SSO_URL",
  "NEXT_PUBLIC_AUTH_FORGOT_PASSWORD_URL",
  "NEXT_PUBLIC_AUTH_LOCAL_FALLBACK",
  "NEXT_PUBLIC_AUTH_LOCAL_PASSWORD",
  "NEXT_PUBLIC_AUTH_DEFAULT_ORGANIZATION_ID",
  "NEXT_PUBLIC_AUTH_DEFAULT_ORGANIZATION_NAME",
  "NEXT_PUBLIC_AUTH_DEFAULT_ROLE",
  "NEXT_PUBLIC_AUTH_DEFAULT_USER_ID",
  "NEXT_PUBLIC_AUTH_DEFAULT_ACCESS_TOKEN",
] as const;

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

const CREDS = { email: "Jane.Doe@Example.com", password: "password123" };

beforeEach(() => {
  request.apiRequest.mockReset();
  sso.discoverSSO.mockReset();
  for (const key of ENV_KEYS) {
    vi.stubEnv(key, "");
    delete process.env[key];
  }
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("getAuthClientConfig", () => {
  it("defaults to the local fallback outside production with no login URL", () => {
    const config = getAuthClientConfig();
    expect(config).toMatchObject({
      providerName: "",
      loginUrl: null,
      ssoUrl: null,
      forgotPasswordUrl: null,
      localFallbackEnabled: true,
      defaultRole: "member",
      defaultOrganizationId: null,
    });
  });

  it("uses /auth/login for the app provider and normalizes the default role", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_PROVIDER", "App");
    vi.stubEnv("NEXT_PUBLIC_AUTH_DEFAULT_ROLE", " ADMIN ");
    vi.stubEnv("NEXT_PUBLIC_AUTH_DEFAULT_ORGANIZATION_ID", " org-9 ");
    const config = getAuthClientConfig();
    expect(config.loginUrl).toBe("/auth/login");
    expect(config.defaultRole).toBe("admin");
    expect(config.defaultOrganizationId).toBe("org-9");
    expect(config.localFallbackEnabled).toBe(true);
  });

  it("treats whitespace-only settings as unset", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_DEFAULT_ORGANIZATION_ID", "   ");
    vi.stubEnv("NEXT_PUBLIC_AUTH_SSO_URL", "  ");
    const config = getAuthClientConfig();
    expect(config.defaultOrganizationId).toBeNull();
    expect(config.ssoUrl).toBeNull();
  });

  it("falls back to member for an unknown default role", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_DEFAULT_ROLE", "emperor");
    expect(getAuthClientConfig().defaultRole).toBe("member");
  });

  it("disables the fallback when a custom login URL is configured", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_PROVIDER", "okta");
    vi.stubEnv("NEXT_PUBLIC_AUTH_LOGIN_URL", " https://id.test/login ");
    const config = getAuthClientConfig();
    expect(config.loginUrl).toBe("https://id.test/login");
    expect(config.localFallbackEnabled).toBe(false);
    expect(config.providerName).toBe("okta");
    vi.stubEnv("NEXT_PUBLIC_AUTH_LOCAL_FALLBACK", "true");
    expect(getAuthClientConfig().localFallbackEnabled).toBe(true);
  });
});

describe("responseToSession", () => {
  const config = () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_DEFAULT_ORGANIZATION_ID", "def-org");
    vi.stubEnv("NEXT_PUBLIC_AUTH_DEFAULT_ORGANIZATION_NAME", "Def Org");
    vi.stubEnv("NEXT_PUBLIC_AUTH_DEFAULT_USER_ID", "def-user");
    vi.stubEnv("NEXT_PUBLIC_AUTH_DEFAULT_ACCESS_TOKEN", "def-token");
    return getAuthClientConfig();
  };

  it("prefers snake_case fields and trims", () => {
    const session = responseToSession(
      {
        user_id: " u1 ",
        email: " e@x.test ",
        role: "Admin",
        organization_id: "o1",
        organization_name: "O One",
        access_token: "t1",
      },
      "login@x.test",
      config(),
    );
    expect(session).toEqual({
      userId: "u1",
      email: "e@x.test",
      role: "admin",
      organizationId: "o1",
      organizationName: "O One",
      accessToken: "t1",
    });
  });

  it("falls through camelCase, sub, token and configured defaults", () => {
    const camel = responseToSession(
      {
        userId: "u2",
        organizationId: "o2",
        organizationName: "O Two",
        token: "t2",
        role: "nope",
      },
      "login@x.test",
      config(),
    );
    expect(camel).toMatchObject({
      userId: "u2",
      email: "login@x.test",
      role: "member",
      organizationId: "o2",
      organizationName: "O Two",
      accessToken: "t2",
    });
    expect(
      responseToSession({ sub: "sub-1" }, "a@b.test", config()),
    ).toMatchObject({
      userId: "sub-1",
      organizationId: "def-org",
      organizationName: "Def Org",
      accessToken: "def-token",
    });
    expect(responseToSession({}, "a@b.test", config())).toMatchObject({
      userId: "def-user",
    });
  });

  it("derives a safe user id from the email when nothing is configured", () => {
    const bare = getAuthClientConfig();
    expect(responseToSession({}, "Weird Name+tag@x.test", bare)).toMatchObject({
      userId: "weird-name-tag",
      organizationId: null,
      organizationName: null,
      accessToken: null,
    });
    expect(responseToSession({}, "@x.test", bare).userId).toBe("user");
  });
});

describe("startLogin against a login URL", () => {
  beforeEach(() => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_LOGIN_URL", "http://api.test/login");
    vi.stubEnv("NEXT_PUBLIC_AUTH_PROVIDER", "app");
  });

  it("posts credentials without auth headers and returns a session", async () => {
    request.apiRequest.mockResolvedValue({
      access_token: "a",
      user_id: "u",
      mfa_enrolment_due_at: " 2026-01-01 ",
    });
    const outcome = await startLogin(CREDS);
    expect(outcome).toMatchObject({
      kind: "session",
      mfaEnrolmentDueAt: "2026-01-01",
      session: { userId: "u", accessToken: "a" },
    });
    expect(request.apiRequest).toHaveBeenCalledWith(
      "http://api.test/login",
      expect.objectContaining({
        method: "POST",
        credentials: "include",
        attachAuth: false,
        attachOrganizationId: false,
        retry: false,
        json: { email: "Jane.Doe@Example.com", password: "password123" },
      }),
    );
  });

  it("returns an MFA challenge with filtered methods", async () => {
    request.apiRequest.mockResolvedValue({
      mfa_required: true,
      challenge_token: " ch ",
      methods: ["totp", "sms", "recovery_code"],
      expires_in: 120,
      enrolment_required: true,
    });
    await expect(startLogin(CREDS)).resolves.toEqual({
      kind: "mfa",
      challenge: {
        challengeToken: "ch",
        methods: ["totp", "recovery_code"],
        expiresIn: 120,
        enrolmentRequired: true,
        email: "Jane.Doe@Example.com",
      },
    });
  });

  it("defaults methods and expiry, and ignores an MFA flag without a token", async () => {
    request.apiRequest.mockResolvedValueOnce({
      mfa_required: true,
      challenge_token: "c",
      expires_in: "soon",
    });
    await expect(startLogin(CREDS)).resolves.toMatchObject({
      kind: "mfa",
      challenge: {
        methods: ["totp", "recovery_code"],
        expiresIn: 0,
        enrolmentRequired: false,
      },
    });
    request.apiRequest.mockResolvedValueOnce({
      mfa_required: true,
      access_token: "a",
    });
    await expect(startLogin(CREDS)).resolves.toMatchObject({ kind: "session" });
  });

  it("reports MFA as an error for session-only callers", async () => {
    request.apiRequest.mockResolvedValue({
      mfa_required: true,
      challenge_token: "c",
    });
    await expect(startLoginSession(CREDS)).rejects.toMatchObject({
      kind: "mfa_required",
    });
    request.apiRequest.mockResolvedValue({ access_token: "a", user_id: "u" });
    await expect(startLoginSession(CREDS)).resolves.toMatchObject({
      userId: "u",
    });
  });

  it.each([
    [
      "unverified email",
      apiError(403, "email_not_verified"),
      "email_not_verified",
    ],
    ["bad credentials", apiError(401), "invalid_credentials"],
    ["locked (423)", apiError(423), "locked_account"],
    ["rate limited", apiError(429), "locked_account"],
    ["locked by code", apiError(400, "account_locked"), "locked_account"],
    ["offline", apiError(0), "network_failure"],
    ["unavailable", apiError(503), "network_failure"],
    ["other API error", apiError(500), "unknown"],
    ["plain error", new Error("boom"), "unknown"],
    [
      "existing flow error",
      new LoginFlowError("not_configured", "x"),
      "not_configured",
    ],
  ])("maps %s to %s", async (_name, error, kind) => {
    request.apiRequest.mockRejectedValue(error);
    await expect(startLogin(CREDS)).rejects.toMatchObject({ kind });
  });

  it("requires an access token for the app provider", async () => {
    request.apiRequest.mockResolvedValue({ user_id: "u" });
    await expect(startLogin(CREDS)).rejects.toMatchObject({
      kind: "not_configured",
    });
  });

  it("validates the form before calling the API", async () => {
    await expect(startLogin({ email: "bad", password: "" })).rejects.toThrow();
    expect(request.apiRequest).not.toHaveBeenCalled();
  });
});

describe("startLogin local fallback", () => {
  it("refuses when neither a login URL nor the fallback is available", async () => {
    vi.stubEnv("NODE_ENV", "production");
    await expect(startLogin(CREDS)).rejects.toMatchObject({
      kind: "not_configured",
    });
  });

  it("checks the configured password and the locked@ convention", async () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_LOCAL_PASSWORD", "letmein-123");
    await expect(startLogin(CREDS)).rejects.toMatchObject({
      kind: "invalid_credentials",
    });
    await expect(
      startLogin({ email: "Locked@example.com", password: "letmein-123" }),
    ).rejects.toMatchObject({ kind: "locked_account" });
    await expect(
      startLogin({ email: "ok@example.com", password: "letmein-123" }),
    ).resolves.toMatchObject({
      kind: "session",
      mfaEnrolmentDueAt: null,
      session: { userId: "ok", role: "member", organizationName: null },
    });
  });

  it("uses configured defaults for the local session", async () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_DEFAULT_USER_ID", "dev");
    vi.stubEnv("NEXT_PUBLIC_AUTH_DEFAULT_ORGANIZATION_ID", "o");
    vi.stubEnv("NEXT_PUBLIC_AUTH_DEFAULT_ORGANIZATION_NAME", "Org");
    vi.stubEnv("NEXT_PUBLIC_AUTH_DEFAULT_ACCESS_TOKEN", "tok");
    await expect(startLogin(CREDS)).resolves.toMatchObject({
      session: {
        userId: "dev",
        organizationId: "o",
        organizationName: "Org",
        accessToken: "tok",
      },
    });
  });
});

describe("role normalization", () => {
  // Regression: auth-login.ts limited its role list to four of the eight
  // AppRole values, so a login response with role "reviewer" was downgraded
  // to member (and so shown member-only actions the backend denies).
  it("keeps every AppRole the backend can return", () => {
    const session = responseToSession(
      { role: "reviewer", user_id: "u" },
      "a@b.test",
      getAuthClientConfig(),
    );
    expect(session.role).toBe("reviewer");
  });

  it("keeps each of the eight backend roles, trimmed and lower-cased", () => {
    for (const role of APP_ROLES) {
      const session = responseToSession(
        { role: `  ${role.toUpperCase()} `, user_id: "u" },
        "a@b.test",
        getAuthClientConfig(),
      );
      expect(session.role).toBe(role);
    }
  });

  it("falls back to the default role for an unknown role", () => {
    const session = responseToSession(
      { role: "superuser", user_id: "u" },
      "a@b.test",
      getAuthClientConfig(),
    );
    expect(session.role).toBe("member");
  });
});

describe("MFA session, SSO and labels", () => {
  it("builds a session from an MFA response", () => {
    expect(
      sessionFromMfaResponse({ access_token: "a", user_id: "u" }, "e@x.test"),
    ).toMatchObject({ userId: "u", accessToken: "a" });
    vi.stubEnv("NEXT_PUBLIC_AUTH_PROVIDER", "app");
    expect(() => sessionFromMfaResponse({ user_id: "u" }, "e@x.test")).toThrow(
      LoginFlowError,
    );
  });

  it("builds SSO start links for absolute, relative and invalid URLs", () => {
    expect(getSsoStartHref("/dashboard")).toBeNull();

    vi.stubEnv("NEXT_PUBLIC_AUTH_SSO_URL", "https://sso.test/start");
    expect(getSsoStartHref("/dashboard")).toBe(
      "https://sso.test/start?next=%2Fdashboard",
    );
    vi.stubEnv("NEXT_PUBLIC_AUTH_SSO_URL", "https://sso.test/start?next=/keep");
    expect(getSsoStartHref("/dashboard")).toBe(
      "https://sso.test/start?next=/keep",
    );
    vi.stubEnv("NEXT_PUBLIC_AUTH_SSO_URL", "/auth/sso");
    expect(getSsoStartHref("/a b")).toBe("/auth/sso?next=%2Fa+b");
    vi.stubEnv("NEXT_PUBLIC_AUTH_SSO_URL", "/auth/sso?next=/x");
    expect(getSsoStartHref("/y")).toBe("/auth/sso?next=%2Fx");
    vi.stubEnv("NEXT_PUBLIC_AUTH_SSO_URL", "http://");
    expect(getSsoStartHref("/y")).toBe("http://");
  });

  it("falls back to a localhost origin without a window", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_SSO_URL", "/auth/sso");
    vi.stubGlobal("window", undefined);
    expect(getSsoStartHref("/y")).toBe("/auth/sso?next=%2Fy");
  });

  it("exposes the forgot-password override and default path", () => {
    expect(getForgotPasswordHref()).toBeNull();
    vi.stubEnv(
      "NEXT_PUBLIC_AUTH_FORGOT_PASSWORD_URL",
      " https://id.test/forgot ",
    );
    expect(getForgotPasswordHref()).toBe("https://id.test/forgot");
    expect(FORGOT_PASSWORD_PATH).toBe("/forgot-password");
  });

  it("discovers SSO for an email address", async () => {
    await expect(discoverSSOForEmail("   ")).resolves.toEqual({
      status: "not_found",
    });
    await expect(discoverSSOForEmail("nodomain")).resolves.toEqual({
      status: "not_found",
    });
    sso.discoverSSO.mockResolvedValueOnce({
      sso_enabled: true,
      redirect_url: "https://idp.test/go",
      domain: "acme.test",
      sso_type: "oidc",
    });
    await expect(discoverSSOForEmail(" A@Acme.test ")).resolves.toEqual({
      status: "found",
      redirectUrl: "https://idp.test/go",
      domain: "acme.test",
      ssoType: "oidc",
    });
    expect(sso.discoverSSO).toHaveBeenCalledWith("a@acme.test");
    sso.discoverSSO.mockResolvedValueOnce({
      sso_enabled: true,
      redirect_url: "https://idp.test/go",
    });
    await expect(discoverSSOForEmail("a@acme.test")).resolves.toMatchObject({
      domain: "",
      ssoType: "saml",
    });
    sso.discoverSSO.mockResolvedValueOnce({ sso_enabled: false });
    await expect(discoverSSOForEmail("a@acme.test")).resolves.toEqual({
      status: "not_found",
    });
    sso.discoverSSO.mockRejectedValueOnce(new Error("down"));
    await expect(discoverSSOForEmail("a@acme.test")).resolves.toEqual({
      status: "error",
    });
  });

  it("formats the provider label", () => {
    expect(getLoginProviderLabel()).toBe("SSO");
    vi.stubEnv("NEXT_PUBLIC_AUTH_PROVIDER", "azure-ad_v2");
    expect(getLoginProviderLabel()).toBe("Azure Ad V2");
  });
});
