import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminSecurityCenterPage } from "@/components/admin/AdminSecurityCenterPage";
import { ApiClientError } from "@/lib/api/errors";

const m = vi.hoisted(() => ({
  session: null as null | Record<string, unknown>,
  sec: {
    caps: vi.fn(),
    policy: vi.fn(),
    posture: vi.fn(),
    sessions: vi.fn(),
  },
  org: { caps: vi.fn(), settings: vi.fn(), profile: vi.fn() },
  team: { caps: vi.fn(), list: vi.fn() },
  audit: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: m.session ? "authenticated" : "unauthenticated",
      session: m.session,
    },
  }),
}));
vi.mock("@/lib/api/security", () => ({
  getSecurityCapabilities: () => m.sec.caps(),
  getLoginPolicy: () => m.sec.policy(),
  getSecurityPosture: () => m.sec.posture(),
  getSessions: () => m.sec.sessions(),
}));
vi.mock("@/lib/api/organization", () => ({
  getOrganizationCapabilities: () => m.org.caps(),
  getOrganizationSettings: () => m.org.settings(),
  getOrganizationProfile: () => m.org.profile(),
}));
vi.mock("@/lib/api/team", () => ({
  getTeamCapabilities: () => m.team.caps(),
  listTeamMembers: (...a: unknown[]) => m.team.list(...a),
}));
vi.mock("@/lib/api/admin-usage", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/admin-usage")>(
    "@/lib/api/admin-usage",
  );
  return { ...actual, listAuditLogs: (...a: unknown[]) => m.audit(...a) };
});

const originalEnv = { ...process.env };

function apiError(status: number, requestId: string | null = null) {
  return new ApiClientError({
    status,
    code: "unknown_error" as never,
    message: `err-${status}`,
    details: null,
    requestId,
    userMessage: `user-${status}`,
    actionMessage: null,
    retryable: false,
  });
}

function auditItem(action: string, over: Record<string, unknown> = {}) {
  return {
    audit_log_id: action,
    organization_id: "org-1",
    user_id: "u",
    action,
    resource_type: "x",
    resource_id: "y",
    request_id: "r",
    result: "success",
    severity: "info",
    ip_address: null,
    session_id: null,
    document_id: null,
    collection_id: null,
    metadata: {},
    created_at: "2026-05-30T07:00:00Z",
    ...over,
  };
}

const fullAudit = [
  "auth.login.succeeded",
  "auth.refresh.failed",
  "document.upload.done",
  "tool.policy.updated",
  "chat.message",
  "api_key.created",
  "admin.user.updated",
].map((a) => auditItem(a));

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminSecurityCenterPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  process.env = {
    ...originalEnv,
    NEXT_PUBLIC_SETTINGS_BILLING_URL: "",
    NEXT_PUBLIC_SETTINGS_API_KEYS_URL: "",
    NEXT_PUBLIC_SETTINGS_WEBHOOKS_URL: "",
    NEXT_PUBLIC_AUTH_SSO_URL: "",
  };
  m.session = {
    userId: "a",
    email: "a@x.com",
    role: "admin",
    organizationId: "org-1",
    organizationName: "Org",
  };
  m.sec.caps.mockReturnValue({
    sessionsEnabled: true,
    loginPolicyEnabled: true,
    postureEnabled: true,
  });
  m.sec.policy.mockResolvedValue({
    domain_allowlist: ["Example.com", "  "],
    session_timeout_hours: 24,
    sso_required: true,
    mfa_required: true,
  });
  m.sec.posture.mockResolvedValue({
    prompt_injection_protection: true,
    citation_validation: true,
    tenant_isolation: true,
    output_validation: true,
    last_audit_at: "not-a-date",
  });
  m.sec.sessions.mockResolvedValue([{ id: "1" }]);
  m.org.caps.mockReturnValue({ settingsEnabled: true, profileEnabled: true });
  m.org.settings.mockResolvedValue({
    retention_days: 30,
    source_download: "admins",
    allowed_email_domains: ["corp.io"],
  });
  m.org.profile.mockResolvedValue({ plan: "Enterprise" });
  m.team.caps.mockReturnValue({ listMembersEnabled: true });
  m.team.list.mockImplementation(async (q: { role?: string }) => ({
    total: q.role === "admin" ? 2 : q.role === "owner" ? 1 : 10,
  }));
  m.audit.mockResolvedValue({ items: fullAudit, total: 7 });
});

afterEach(() => {
  process.env = { ...originalEnv };
});

describe("AdminSecurityCenterPage cov2", () => {
  it("renders a healthy posture with no warnings", async () => {
    process.env.NEXT_PUBLIC_SETTINGS_API_KEYS_URL = "/keys";
    process.env.NEXT_PUBLIC_SETTINGS_WEBHOOKS_URL = "/hooks";
    renderPage();
    await screen.findByText("Enterprise");
    await waitFor(() => expect(screen.getByText("30d")).toBeInTheDocument());
    expect(screen.getByText("Healthy")).toBeInTheDocument();
    expect(screen.getByText("Keys Configured")).toBeInTheDocument();
    expect(screen.getByText("2 Domains")).toBeInTheDocument();
    expect(
      screen.getByText(
        "No active warnings were detected from available controls.",
      ),
    ).toBeInTheDocument();
    // internal API-key link is a router link, not external
    const keys = screen.getByRole("link", { name: /^API keys/i });
    expect(keys).toHaveAttribute("href", "/keys");
    expect(keys).not.toHaveAttribute("target");
    expect(screen.getByText("not-a-date")).toBeInTheDocument();
  });

  it("raises every warning for a weak posture and unavailable controls", async () => {
    m.sec.caps.mockReturnValue({
      sessionsEnabled: false,
      loginPolicyEnabled: true,
      postureEnabled: true,
    });
    m.sec.policy.mockResolvedValue({
      domain_allowlist: [],
      session_timeout_hours: 500,
      sso_required: false,
      mfa_required: false,
    });
    m.sec.posture.mockResolvedValue({
      prompt_injection_protection: false,
      citation_validation: false,
      tenant_isolation: false,
      output_validation: false,
      last_audit_at: null,
    });
    m.org.caps.mockReturnValue({
      settingsEnabled: false,
      profileEnabled: false,
    });
    m.team.caps.mockReturnValue({ listMembersEnabled: false });
    m.audit.mockResolvedValue({
      items: [
        auditItem("misc.event", { result: "failure", severity: " CRITICAL " }),
        auditItem("misc.two", { severity: "high" }),
        auditItem("misc.three", { severity: undefined }),
      ],
      total: 3,
    });
    renderPage();
    await screen.findByText("Warning");
    const html = document.body.textContent ?? "";
    expect(html).toContain("Team listing disabled");
    expect(html).toContain("Open");
    expect(html).toContain("Not Configured");
    expect(html).toContain("Default Policy");
    // 12+ warning cards: high severity -> Fix now action, medium -> Review
    expect(
      screen.getAllByRole("link", { name: "Fix Now" }).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getAllByRole("link", { name: "Review" }).length,
    ).toBeGreaterThan(0);
    // controls without href render as non-link articles
    expect(screen.getAllByText("N/A").length).toBe(2);
    expect(m.team.list).not.toHaveBeenCalled();
    expect(m.org.settings).not.toHaveBeenCalled();
    expect(m.sec.sessions).not.toHaveBeenCalled();
  });

  it("shows empty-audit warnings and external control links", async () => {
    process.env.NEXT_PUBLIC_SETTINGS_BILLING_URL = "https://b.example.com";
    m.audit.mockResolvedValue({ items: [], total: 0 });
    m.org.settings.mockResolvedValue({
      retention_days: null,
      source_download: "all",
      allowed_email_domains: [],
    });
    renderPage();
    const billing = await screen.findByRole("link", {
      name: /Billing and plan controls/i,
    });
    expect(billing).toHaveAttribute("target", "_blank");
    expect(
      await screen.findByText("No retention limit configured"),
    ).toBeInTheDocument();
  });

  it("summarizes sessions and retention loading and error states", async () => {
    m.sec.sessions.mockRejectedValue(apiError(500));
    m.audit.mockRejectedValue(apiError(500));
    m.org.caps.mockReturnValue({
      settingsEnabled: true,
      profileEnabled: false,
    });
    m.org.settings.mockReturnValue(new Promise(() => {}));
    renderPage();
    await screen.findByText("Loading security signals...");
  });

  it.each([
    ["settings", () => m.org.settings],
    ["posture", () => m.sec.posture],
    ["team", () => m.team.list],
  ])("shows the first failing query message for %s", async (_n, pick) => {
    pick().mockRejectedValue(apiError(500));
    renderPage();
    expect(await screen.findByText("user-500")).toBeInTheDocument();
  });

  it("falls back to default links for blank env values and reports session errors", async () => {
    process.env.NEXT_PUBLIC_SETTINGS_BILLING_URL = "   ";
    m.sec.sessions.mockRejectedValue(apiError(500));
    m.org.settings.mockResolvedValue({
      retention_days: 30,
      source_download: "admins",
      allowed_email_domains: ["  ", "Corp.io"],
    });
    renderPage();
    const billing = await screen.findByRole("link", {
      name: /Billing and plan controls/i,
    });
    expect(billing).toHaveAttribute("href", "/settings?tab=billing");
    await waitFor(() => expect(m.sec.sessions).toHaveBeenCalled());
    expect(await screen.findByText("2 Domains")).toBeInTheDocument();
  });

  it("renders a retryable error for failed security queries", async () => {
    const user = userEvent.setup();
    m.sec.policy.mockRejectedValueOnce(apiError(500));
    renderPage();
    const retry = await screen.findByRole("button", {
      name: /retry|try again/i,
    });
    await user.click(retry);
    await waitFor(() => expect(m.sec.policy).toHaveBeenCalledTimes(2));
  });

  it.each([
    ["policy", () => m.sec.policy],
    ["settings", () => m.org.settings],
    ["posture", () => m.sec.posture],
    ["team", () => m.team.list],
  ])("shows the rate limit state for %s", async (_name, pick) => {
    const user = userEvent.setup();
    pick().mockRejectedValueOnce(apiError(429));
    renderPage();
    const retry = await screen.findByRole("button", {
      name: /retry|try again/i,
    });
    await user.click(retry);
    await waitFor(() => expect(pick()).toHaveBeenCalled());
  });

  it("shows the audit rate limit state and retries", async () => {
    const user = userEvent.setup();
    m.audit.mockRejectedValueOnce(apiError(429));
    renderPage();
    const retry = await screen.findByRole("button", {
      name: /retry|try again/i,
    });
    await user.click(retry);
    await waitFor(() => expect(m.audit).toHaveBeenCalledTimes(2));
  });

  it.each([
    ["policy", () => m.sec.policy],
    ["posture", () => m.sec.posture],
    ["sessions", () => m.sec.sessions],
    ["settings", () => m.org.settings],
    ["profile", () => m.org.profile],
    ["team", () => m.team.list],
    ["audit", () => m.audit],
  ])("shows the forbidden state when %s is denied", async (_n, pick) => {
    pick().mockRejectedValue(apiError(403, "req-777"));
    renderPage();
    await screen.findByText("Security center unavailable");
    expect(screen.getByText(/req-777/)).toBeInTheDocument();
  });

  it("shows an error when the session has no organization", async () => {
    m.session = { ...m.session, organizationId: null };
    m.audit.mockResolvedValue({ items: [], total: 0 });
    renderPage();
    await waitFor(() =>
      expect(
        screen.queryByText("Security Posture Summary"),
      ).not.toBeInTheDocument(),
    );
    expect(m.audit).toHaveBeenCalledWith(
      expect.objectContaining({ organization_id: undefined }),
    );
  });

  it("restricts members", () => {
    m.session = { ...m.session, role: "member" };
    renderPage();
    expect(screen.getByText("Security center restricted")).toBeInTheDocument();
    expect(within(document.body).queryByText("Healthy")).toBeNull();
  });
});
