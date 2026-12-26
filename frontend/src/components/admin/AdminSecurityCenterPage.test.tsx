import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminSecurityCenterPage } from "@/components/admin/AdminSecurityCenterPage";
import { securityTodos } from "@/components/admin/security/todo";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  session: null as unknown,
  can: true,
  policy: vi.fn(),
  posture: vi.fn(),
  sessions: vi.fn(),
  organization: vi.fn(),
  members: vi.fn(),
  audit: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: { session: m.session } }),
}));
vi.mock("@/lib/api/security", () => ({
  getSecurityCapabilities: () => ({
    loginPolicyEnabled: m.can,
    postureEnabled: m.can,
    sessionsEnabled: m.can,
  }),
  getLoginPolicy: () => m.policy(),
  getSecurityPosture: () => m.posture(),
  getSessions: () => m.sessions(),
}));
vi.mock("@/lib/api/organization", () => ({
  getOrganizationCapabilities: () => ({ settingsEnabled: m.can }),
  getOrganizationSettings: () => m.organization(),
}));
vi.mock("@/lib/api/team", () => ({
  getTeamCapabilities: () => ({ listMembersEnabled: m.can }),
  listTeamMembers: (query: { role?: string }) => m.members(query),
}));
vi.mock("@/lib/api/admin-usage", () => ({
  listAuditLogs: (query: unknown) => m.audit(query),
}));

const policy = (over = {}) => ({
  domain_allowlist: ["Acme.com"],
  session_timeout_hours: 24,
  sso_required: true,
  invite_only: true,
  mfa_required: true,
  mfa_grace_period_days: 7,
  ...over,
});
const event = (action: string, over = {}) => ({
  id: action,
  action,
  result: "success",
  severity: null,
  ...over,
});
const allKinds = [
  "auth.login.success",
  "auth.refresh.failed",
  "document.upload.done",
  "policy.updated",
  "chat.shared",
  "api_key.created",
  "admin.updated",
].map((action) => event(action));

beforeEach(() => {
  vi.resetAllMocks();
  m.can = true;
  m.session = { role: "owner", organizationId: "org-1" };
  m.policy.mockResolvedValue(policy());
  m.posture.mockResolvedValue({ last_audit_at: "2026-06-05T00:00:00Z" });
  m.sessions.mockResolvedValue([{ id: "s1" }, { id: "s2" }]);
  m.organization.mockResolvedValue({
    retention_days: 90,
    source_download: "admins",
    allowed_email_domains: ["acme.com", "partner.org"],
  });
  m.members.mockImplementation(({ role }) =>
    Promise.resolve({ total: role === "owner" ? 1 : role ? 3 : 40 }),
  );
  m.audit.mockResolvedValue({ items: allKinds, total: 7 });
});

describe("AdminSecurityCenterPage", () => {
  it("is closed to other roles and when the server denies access", async () => {
    m.session = { role: "member", organizationId: "org-1" };
    const { unmount } = renderWithProviders(<AdminSecurityCenterPage />);
    expect(screen.getByText("Security center restricted")).toBeInTheDocument();
    expect(m.audit).not.toHaveBeenCalled();
    unmount();
    m.session = { role: "admin", organizationId: null };
    m.members.mockRejectedValue(apiError(403));
    renderWithProviders(<AdminSecurityCenterPage />);
    expect(
      await screen.findByText("Security center unavailable"),
    ).toBeInTheDocument();
  });

  it("says when nothing is left to do and shows the state", async () => {
    renderWithProviders(<AdminSecurityCenterPage />);
    expect(await screen.findByText(/Nothing to do/)).toBeInTheDocument();
    expect(
      screen.getByText("1 owners and 3 admins of 40 people"),
    ).toBeInTheDocument();
    expect(screen.getByText("acme.com, partner.org")).toBeInTheDocument();
    expect(screen.getByText("90 days")).toBeInTheDocument();
    expect(
      screen.getByRole("link", {
        name: "7 events; in the latest 100: 0 failed, 0 severe",
      }),
    ).toHaveAttribute("href", "/admin/security/audit-log");
    expect(m.audit).toHaveBeenCalledWith(
      expect.objectContaining({ organization_id: "org-1", limit: 100 }),
    );
  });

  it("lists what to improve with a link to the setting", async () => {
    m.policy.mockResolvedValue(
      policy({ domain_allowlist: [], mfa_required: false }),
    );
    m.organization.mockResolvedValue({
      retention_days: null,
      source_download: "all",
    });
    m.posture.mockResolvedValue({ tenant_isolation: false });
    m.audit.mockResolvedValue({
      items: [
        event("admin.updated", { result: "failure", severity: " High " }),
      ],
      total: null,
    });
    renderWithProviders(<AdminSecurityCenterPage />);
    expect(
      await screen.findByRole("link", {
        name: "Open: Two-step verification is not required",
      }),
    ).toHaveAttribute("href", "/admin/security/policy");
    expect(
      screen.getByRole("link", { name: "Open: Data is kept forever" }),
    ).toHaveAttribute("href", "/admin/organization/defaults");
    expect(
      screen.getByText(/login and logout, token refresh failures/),
    ).toBeInTheDocument();
    expect(screen.getByText("All")).toBeInTheDocument();
    // Only the server decides this, so there is no setting to open.
    expect(screen.getAllByRole("heading", { level: 3 })).toHaveLength(
      screen.getAllByRole("link", { name: /^Open: / }).length + 1,
    );
    expect(screen.getByText("No limit")).toBeInTheDocument();
    expect(screen.getByText(/1 failed, 1 severe/)).toBeInTheDocument();
  });

  it("never hides a failed check", async () => {
    m.policy.mockRejectedValue(apiError(500, "Policy is down"));
    renderWithProviders(<AdminSecurityCenterPage />);
    expect(await screen.findByText("Policy is down")).toBeInTheDocument();
    expect(await screen.findByText(/can be incomplete/)).toBeInTheDocument();
    expect(screen.getByText("Could not be loaded")).toBeInTheDocument();
    m.policy.mockResolvedValue(policy());
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() =>
      expect(screen.queryByText("Policy is down")).toBeNull(),
    );
    expect(await screen.findByText(/Nothing to do/)).toBeInTheDocument();
  });

  it("says what this installation does not offer", async () => {
    m.can = false;
    renderWithProviders(<AdminSecurityCenterPage />);
    expect(await screen.findByText(/Nothing to do/)).toBeInTheDocument();
    expect(screen.getAllByText("Not available here")).toHaveLength(5);
    expect(m.policy).not.toHaveBeenCalled();
  });
});

describe("securityTodos", () => {
  const none = {
    policy: undefined,
    posture: undefined,
    organization: undefined,
    audit: undefined,
  };
  const ids = (signals: object) =>
    securityTodos({ ...none, ...signals } as Parameters<
      typeof securityTodos
    >[0]).map((todo) => todo.id);

  it("does not call unknown settings a problem", () => {
    expect(ids({})).toEqual([]);
    expect(ids({ posture: { tenant_isolation: null } })).toEqual([]);
  });

  it("puts urgent items first", () => {
    expect(
      ids({
        policy: policy({
          mfa_required: false,
          sso_required: false,
          session_timeout_hours: null,
        }),
        posture: {
          tenant_isolation: false,
          prompt_injection_protection: false,
          citation_validation: false,
          output_validation: false,
        },
        audit: [],
      }),
    ).toEqual([
      "mfa-disabled",
      "tenant-isolation-inactive",
      "prompt-injection-disabled",
      "citation-validation-disabled",
      "output-validation-disabled",
      "sso-optional",
      "session-timeout-weak",
      "audit-events-empty",
    ]);
  });
});
