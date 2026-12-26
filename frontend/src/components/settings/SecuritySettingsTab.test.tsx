import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SecurityPolicyPage } from "@/components/admin/console/SecurityPolicyPage";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { StepUpCancelledError } from "@/lib/auth/step-up";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  session: null as unknown,
  capabilities: {} as Record<string, boolean>,
  provider: "app" as string | undefined,
  policy: vi.fn(),
  savePolicy: vi.fn(),
  posture: vi.fn(),
  sessions: vi.fn(),
  signOut: vi.fn(),
  signOutOthers: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: { session: m.session } }),
}));
vi.mock("@/lib/runtime-config", async (original) => ({
  ...(await original<typeof import("@/lib/runtime-config")>()),
  getFrontendRuntimeConfig: () => ({ authProviderRaw: m.provider }),
}));
vi.mock("@/components/settings/security/MfaSection", () => ({
  MfaSection: () => <div data-testid="mfa" />,
}));
vi.mock("@/lib/api/security", () => ({
  getSecurityCapabilities: () => m.capabilities,
  getLoginPolicy: () => m.policy(),
  updateLoginPolicy: (payload: unknown) => m.savePolicy(payload),
  getSecurityPosture: () => m.posture(),
  getSessions: () => m.sessions(),
  revokeSession: (id: string) => m.signOut(id),
  revokeAllOtherSessions: () => m.signOutOthers(),
}));

const session = (over: Partial<AuthenticatedSession> = {}) => ({
  userId: "u1",
  email: "ada@acme.com",
  role: "owner",
  organizationId: "org-1",
  organizationName: "Acme",
  accessToken: "token-that-must-not-show",
  refreshToken: "refresh-that-must-not-show",
  ...over,
});
const policy = (over: Record<string, unknown> = {}) => ({
  domain_allowlist: ["acme.com"],
  session_timeout_hours: 24,
  sso_required: false,
  invite_only: false,
  mfa_required: false,
  mfa_grace_period_days: 7,
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const dialog = () => within(screen.getByRole("dialog"));
const save = () => press("Save rules");
const openRules = async () => {
  renderWithProviders(<SecurityPolicyPage />);
  await screen.findByLabelText("Allowed email domains");
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.unstubAllEnvs();
  m.session = session();
  m.provider = "app";
  m.capabilities = {
    loginPolicyEnabled: true,
    postureEnabled: true,
    sessionsEnabled: true,
    revokeSessionEnabled: true,
    revokeAllSessionsEnabled: true,
  };
  m.policy.mockResolvedValue(policy());
  m.posture.mockResolvedValue({});
  m.sessions.mockResolvedValue([]);
});

describe("sign-in rules", () => {
  it("saves changed rules without a warning when nobody loses access", async () => {
    m.savePolicy.mockImplementation((payload) => Promise.resolve(payload));
    await openRules();
    expect(screen.getByRole("button", { name: "Save rules" })).toBeDisabled();
    fireEvent.click(screen.getByLabelText("Only invited people can join"));
    fireEvent.change(screen.getByLabelText("Allowed email domains"), {
      target: { value: "Acme.com,  partner.org" },
    });
    fireEvent.change(screen.getByLabelText("Sign out after no activity for"), {
      target: { value: "" },
    });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Save rules" })).toBeEnabled(),
    );
    save();
    expect(await screen.findByText("The rules are saved.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(m.savePolicy).toHaveBeenCalledWith({
      domain_allowlist: ["acme.com", "partner.org"],
      session_timeout_hours: null,
      sso_required: false,
      invite_only: true,
      mfa_required: false,
      mfa_grace_period_days: 7,
    });
  });

  it("asks before it saves rules that can lock people out", async () => {
    await openRules();
    fireEvent.click(screen.getByLabelText("Only allow single sign-on"));
    fireEvent.click(screen.getByLabelText("Require two-step verification"));
    fireEvent.change(screen.getByLabelText("Allowed email domains"), {
      target: { value: "other.org" },
    });
    expect(await screen.findByText(/including you/)).toBeInTheDocument();
    expect(screen.getByText(/lock yourself out/)).toHaveTextContent("acme.com");
    expect(screen.getByText(/for 7 more days/)).toBeInTheDocument();
    save();
    await screen.findByRole("dialog");
    expect(m.savePolicy).not.toHaveBeenCalled();
    fireEvent.click(dialog().getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();

    m.savePolicy.mockRejectedValue(apiError(500, "Not saved"));
    save();
    await screen.findByRole("dialog");
    fireEvent.click(dialog().getByRole("button", { name: "Save anyway" }));
    expect(await screen.findByText("Not saved")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("explains that the own second step comes first, and hides a cancelled check", async () => {
    await openRules();
    fireEvent.click(screen.getByLabelText("Only invited people can join"));
    const error = Object.assign(apiError(409), {
      code: "enrol_before_requiring",
    });
    m.savePolicy.mockRejectedValueOnce(error);
    save();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /for yourself before requiring it/,
    );
    m.savePolicy.mockRejectedValueOnce(new StepUpCancelledError());
    save();
    await waitFor(() => expect(m.savePolicy).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("checks the days people get for the second step", async () => {
    m.policy.mockResolvedValue(policy({ mfa_required: true }));
    await openRules();
    const days = screen.getByLabelText("Grace period (days)");
    fireEvent.change(days, { target: { value: "91" } });
    save();
    expect(
      await screen.findByText("Enter a number from 0 to 90."),
    ).toBeInTheDocument();
    fireEvent.change(days, { target: { value: "x" } });
    save();
    await waitFor(() => expect(m.savePolicy).not.toHaveBeenCalled());
  });

  it("shows an unusual or missing time limit as it is", async () => {
    m.session = session({ email: null });
    m.policy.mockResolvedValue(policy({ session_timeout_hours: 12 }));
    const { unmount } = renderWithProviders(<SecurityPolicyPage />);
    expect(
      await screen.findByLabelText("Sign out after no activity for"),
    ).toHaveDisplayValue("12 hours");
    unmount();
    m.policy.mockResolvedValue(policy({ session_timeout_hours: null }));
    await openRules();
    expect(
      screen.getByLabelText("Sign out after no activity for"),
    ).toHaveDisplayValue("No limit");
  });

  it("is hidden from other roles and explained when not offered", async () => {
    m.session = session({ role: "member" });
    const { unmount } = renderWithProviders(<SecurityPolicyPage />);
    expect(screen.queryByText("Sign-in rules for everyone")).toBeNull();
    expect(m.policy).not.toHaveBeenCalled();
    unmount();
    m.session = session({ role: "admin" });
    m.capabilities = {};
    renderWithProviders(<SecurityPolicyPage />);
    expect(screen.getByText(/runs this installation/)).toBeInTheDocument();
    expect(screen.getByText(/list of devices is not/)).toBeInTheDocument();
    expect(await screen.findByText(/does not report/)).toBeInTheDocument();
  });

  it("shows load errors of every part with a retry", async () => {
    [m.policy, m.posture, m.sessions].forEach((call) =>
      call.mockRejectedValue(apiError(500)),
    );
    renderWithProviders(<SecurityPolicyPage />);
    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(3),
    );
    m.policy.mockResolvedValue(policy());
    m.posture.mockResolvedValue({});
    m.sessions.mockResolvedValue([]);
    screen
      .getAllByRole("button", { name: "Retry" })
      .forEach((button) => fireEvent.click(button));
    expect(await screen.findByText("No devices")).toBeInTheDocument();
    expect(
      await screen.findByLabelText("Allowed email domains"),
    ).toBeInTheDocument();
  });
});

describe("devices", () => {
  const devices = [
    {
      id: "s1",
      device: "Firefox",
      location: "Berlin",
      last_active_at: "2026-06-05T00:00:00Z",
      is_current: true,
    },
    { id: "s2", device: "Phone", location: null, last_active_at: null },
  ];

  it("signs out one device after asking, and shows a failure", async () => {
    m.sessions.mockResolvedValue(devices);
    renderWithProviders(<SecurityPolicyPage />);
    expect(await screen.findByText("This device")).toBeInTheDocument();
    m.signOut.mockRejectedValueOnce(apiError(500, "Not signed out"));
    press("Sign out");
    expect(screen.getByRole("dialog")).toHaveAccessibleName("Sign out Phone?");
    fireEvent.click(dialog().getByRole("button", { name: "Sign out" }));
    expect(await dialog().findByText("Not signed out")).toBeInTheDocument();
    m.signOut.mockResolvedValue(undefined);
    fireEvent.click(dialog().getByRole("button", { name: "Sign out" }));
    expect(await screen.findByText("Signed out.")).toBeInTheDocument();
    expect(m.signOut).toHaveBeenLastCalledWith("s2");
  });

  it("signs out all other devices after asking", async () => {
    m.sessions.mockResolvedValue(devices);
    renderWithProviders(<SecurityPolicyPage />);
    await screen.findByText("Phone");
    press("Sign out all other devices");
    fireEvent.click(dialog().getByRole("button", { name: "Cancel" }));
    expect(m.signOutOthers).not.toHaveBeenCalled();
    press("Sign out all other devices");
    fireEvent.click(
      dialog().getByRole("button", { name: "Sign out all other devices" }),
    );
    expect(await screen.findByText("Signed out.")).toBeInTheDocument();
  });

  it("offers no sign-out the server does not support", async () => {
    m.capabilities = { sessionsEnabled: true };
    m.sessions.mockResolvedValue(devices);
    renderWithProviders(<SecurityPolicyPage />);
    await screen.findByText("Phone");
    expect(screen.queryByRole("button", { name: /Sign out/ })).toBeNull();
  });
});

describe("protection of answers and details", () => {
  it("names what is on, off and unknown", async () => {
    m.posture.mockResolvedValue({
      prompt_injection_protection: true,
      citation_validation: false,
      last_audit_at: "2026-06-05T00:00:00Z",
    });
    renderWithProviders(<SecurityPolicyPage />);
    expect(await screen.findByText("Off")).toBeInTheDocument();
    expect(screen.getByText("On")).toBeInTheDocument();
    expect(screen.getAllByText("Not known")).toHaveLength(3);
    expect(screen.getByText(/Last checked/)).toBeInTheDocument();
  });

  it("shows facts about the own sign-in but never a token", () => {
    const { container, unmount } = renderWithProviders(<SecurityPolicyPage />);
    expect(screen.getByText("ada@acme.com")).toBeInTheDocument();
    expect(screen.getByText("Owner")).toBeInTheDocument();
    expect(screen.getByText("org-1")).toBeInTheDocument();
    expect(container.innerHTML).not.toMatch(/must-not-show/);
    unmount();

    const payload = btoa(JSON.stringify({ exp: 4_000_000_000 }));
    m.provider = undefined;
    m.session = session({
      email: null,
      organizationId: null,
      accessToken: `h.${payload}.s`,
    });
    const second = renderWithProviders(<SecurityPolicyPage />);
    expect(second.container.querySelector("details time")).not.toBeNull();
    second.unmount();
    m.session = session({ accessToken: undefined });
    renderWithProviders(<SecurityPolicyPage />);
    expect(screen.getByText("Renewed")).toBeInTheDocument();
  });

  it("links to the password page of the installation or the profile", () => {
    const { unmount } = renderWithProviders(<SecurityPolicyPage />);
    const link = () => screen.getByRole("link", { name: "Change password" });
    expect(link()).toHaveAttribute("href", "/user/profile");
    unmount();
    vi.stubEnv("NEXT_PUBLIC_SECURITY_CHANGE_PASSWORD_URL", "/idp/password");
    m.session = null;
    renderWithProviders(<SecurityPolicyPage />);
    expect(link()).toHaveAttribute("href", "/idp/password");
    expect(screen.queryByText("Details of your sign-in")).toBeNull();
  });
});
