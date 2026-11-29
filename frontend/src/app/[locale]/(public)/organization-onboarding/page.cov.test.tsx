import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import OrganizationOnboardingPage from "./page";
import { trackActivationEvent } from "@/lib/analytics";
import type { SessionState } from "@/lib/auth-session";
import * as onboardingLib from "@/lib/organization-onboarding";

const mockState = vi.hoisted(() => ({
  replace: vi.fn(),
  authState: { status: "loading", session: null } as SessionState,
  setAuthenticatedSession: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mockState.replace }),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: mockState.authState,
    setAuthenticatedSession: mockState.setAuthenticatedSession,
    signOut: vi.fn(),
  }),
}));

vi.mock("@/lib/analytics", () => ({
  trackActivationEvent: vi.fn().mockResolvedValue(undefined),
}));

function authenticated(): SessionState {
  return {
    status: "authenticated",
    session: {
      userId: "user-1",
      email: "owner@example.com",
      role: "member",
      organizationId: null,
      organizationName: null,
      accessToken: "token-1",
    },
  };
}

async function ready() {
  await screen.findByRole("heading", { name: "Organization onboarding" });
}

async function next() {
  await userEvent.click(screen.getByRole("button", { name: "Next" }));
}

describe("OrganizationOnboardingPage coverage", () => {
  beforeEach(() => {
    mockState.replace.mockReset();
    mockState.setAuthenticatedSession.mockReset();
    vi.mocked(trackActivationEvent).mockClear();
    mockState.authState = authenticated();
    vi.spyOn(
      onboardingLib,
      "loadOrganizationOnboardingDraft",
    ).mockResolvedValue(null);
    vi.spyOn(
      onboardingLib,
      "persistOrganizationOnboardingDraft",
    ).mockResolvedValue();
    vi.spyOn(onboardingLib, "clearOnboardingDraft").mockImplementation(
      () => undefined,
    );
    vi.spyOn(onboardingLib, "completeOrganizationOnboarding").mockResolvedValue(
      {
        organizationId: "org-1",
        organizationName: "Acme",
        role: "admin",
      },
    );
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows the preparing state while the session is loading", () => {
    mockState.authState = { status: "loading", session: null } as SessionState;
    render(<OrganizationOnboardingPage />);
    expect(
      screen.getByRole("heading", { name: "Preparing organization setup" }),
    ).toBeInTheDocument();
    expect(mockState.replace).not.toHaveBeenCalled();
  });

  it("hydrates a saved draft and keeps its invites", async () => {
    vi.spyOn(
      onboardingLib,
      "loadOrganizationOnboardingDraft",
    ).mockResolvedValue({
      workspaceName: "Saved Workspace",
      domainAllowlistText: "acme.org",
      defaultAccessRole: "viewer",
      allowSelfServeJoin: false,
      invites: [{ email: "a@acme.org", role: "admin" }],
    });
    render(<OrganizationOnboardingPage />);
    await ready();
    await waitFor(() =>
      expect(screen.getByLabelText("Workspace name")).toHaveValue(
        "Saved Workspace",
      ),
    );
    await next();
    expect(screen.getByLabelText("Default access role")).toHaveValue("viewer");
    await next();
    expect(screen.getByPlaceholderText("teammate@company.com")).toHaveValue(
      "a@acme.org",
    );
  });

  it("falls back to one empty invite when the draft has none", async () => {
    vi.spyOn(
      onboardingLib,
      "loadOrganizationOnboardingDraft",
    ).mockResolvedValue({
      workspaceName: "Saved",
      domainAllowlistText: "",
      defaultAccessRole: "member",
      allowSelfServeJoin: true,
      invites: [],
    });
    render(<OrganizationOnboardingPage />);
    await ready();
    await waitFor(() =>
      expect(screen.getByLabelText("Workspace name")).toHaveValue("Saved"),
    );
    await next();
    await next();
    expect(screen.getAllByPlaceholderText("teammate@company.com")).toHaveLength(
      1,
    );
  });

  it("shows a safe error when loading the draft fails", async () => {
    vi.spyOn(
      onboardingLib,
      "loadOrganizationOnboardingDraft",
    ).mockRejectedValue(
      new onboardingLib.OrganizationOnboardingError(
        "unknown",
        "Draft storage is unavailable.",
      ),
    );
    render(<OrganizationOnboardingPage />);
    await ready();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Draft storage is unavailable.",
    );
  });

  it("uses the generic message for errors without a safe message", async () => {
    vi.spyOn(
      onboardingLib,
      "loadOrganizationOnboardingDraft",
    ).mockRejectedValue(new Error("secret internals"));
    render(<OrganizationOnboardingPage />);
    await ready();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(
      "Unable to complete organization onboarding. Please try again.",
    );
    expect(alert).not.toHaveTextContent("secret internals");
  });

  it("uses the generic message for a blank safe message", async () => {
    vi.spyOn(
      onboardingLib,
      "loadOrganizationOnboardingDraft",
    ).mockRejectedValue({ safeMessage: "  " });
    render(<OrganizationOnboardingPage />);
    await ready();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Unable to complete organization onboarding. Please try again.",
    );
  });

  it("ignores a draft that resolves or fails after unmount", async () => {
    let resolveDraft: (value: null) => void = () => {};
    vi.spyOn(
      onboardingLib,
      "loadOrganizationOnboardingDraft",
    ).mockReturnValueOnce(
      new Promise((resolve) => {
        resolveDraft = resolve;
      }),
    );
    const first = render(<OrganizationOnboardingPage />);
    first.unmount();
    resolveDraft(null);

    let rejectDraft: (reason: unknown) => void = () => {};
    vi.spyOn(
      onboardingLib,
      "loadOrganizationOnboardingDraft",
    ).mockReturnValueOnce(
      new Promise((_, reject) => {
        rejectDraft = reject;
      }),
    );
    const second = render(<OrganizationOnboardingPage />);
    second.unmount();
    rejectDraft(new Error("late"));
    await Promise.resolve();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("validates domains and invites, supports add and remove, and goes back", async () => {
    render(<OrganizationOnboardingPage />);
    await ready();
    expect(screen.getByRole("button", { name: "Back" })).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Workspace name"), "Acme");
    await next();

    await userEvent.type(
      screen.getByLabelText("Domain allowlist (optional)"),
      "not a domain!",
    );
    await next();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Invalid domain in allowlist",
    );
    await userEvent.clear(screen.getByLabelText("Domain allowlist (optional)"));
    await userEvent.type(
      screen.getByLabelText("Domain allowlist (optional)"),
      "acme.org",
    );
    await userEvent.selectOptions(
      screen.getByLabelText("Default access role"),
      "viewer",
    );
    await userEvent.click(screen.getByRole("checkbox"));
    await next();

    // Invites step: the only row cannot be removed
    expect(screen.getByRole("button", { name: "Remove" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Add invite" }));
    await userEvent.click(screen.getByRole("button", { name: "Add invite" }));
    const emails = screen.getAllByPlaceholderText("teammate@company.com");
    expect(emails).toHaveLength(3);
    await userEvent.type(emails[0], "dup@acme.org");
    await userEvent.type(emails[1], "DUP@acme.org");
    await userEvent.type(emails[2], "bad-email");
    await next();
    const alerts = await screen.findAllByRole("alert");
    expect(alerts.map((a) => a.textContent)).toEqual(
      expect.arrayContaining([
        "Duplicate invite email",
        "Enter a valid invite email",
      ]),
    );

    await userEvent.click(screen.getAllByRole("button", { name: "Remove" })[2]);
    await userEvent.click(screen.getAllByRole("button", { name: "Remove" })[1]);
    expect(screen.getAllByPlaceholderText("teammate@company.com")).toHaveLength(
      1,
    );
    await next();

    // Review step
    expect(screen.getByText("Acme")).toBeInTheDocument();
    expect(screen.getByText("acme.org")).toBeInTheDocument();
    expect(screen.getByText("dup@acme.org (member)")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getAllByPlaceholderText("teammate@company.com")).toHaveLength(
      1,
    );
  });

  it("shows the empty review messages when nothing optional was entered", async () => {
    render(<OrganizationOnboardingPage />);
    await ready();
    await userEvent.type(screen.getByLabelText("Workspace name"), "Acme");
    await next();
    await next();
    await next();
    expect(
      screen.getByText("No domain restrictions configured."),
    ).toBeInTheDocument();
    expect(screen.getByText("No initial invites added.")).toBeInTheDocument();
  });

  it("saves the draft, reports failure, and resets", async () => {
    const persist = vi
      .spyOn(onboardingLib, "persistOrganizationOnboardingDraft")
      .mockRejectedValueOnce(new Error("disk full"))
      .mockResolvedValueOnce();
    render(<OrganizationOnboardingPage />);
    await ready();
    await userEvent.type(screen.getByLabelText("Workspace name"), "Acme");
    await userEvent.click(screen.getByRole("button", { name: "Save draft" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Unable to complete organization onboarding. Please try again.",
    );
    await userEvent.click(screen.getByRole("button", { name: "Save draft" }));
    expect(
      await screen.findByText("Draft saved. You can resume onboarding later."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(persist).toHaveBeenCalledTimes(2);
    expect(persist.mock.calls[1][0]).toMatchObject({ workspaceName: "Acme" });

    await next();
    await userEvent.click(screen.getByRole("button", { name: "Reset" }));
    expect(onboardingLib.clearOnboardingDraft).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Draft cleared.")).toBeInTheDocument();
    expect(screen.getByLabelText("Workspace name")).toHaveValue("");
  });

  it("redirects to the dashboard when completing without a session object", async () => {
    mockState.authState = {
      status: "authenticated",
      session: null,
    } as unknown as SessionState;
    render(<OrganizationOnboardingPage />);
    await ready();
    await userEvent.type(screen.getByLabelText("Workspace name"), "Acme");
    await next();
    await next();
    await next();
    await userEvent.click(
      screen.getByRole("button", { name: "Complete setup" }),
    );
    await waitFor(() =>
      expect(mockState.replace).toHaveBeenCalledWith("/dashboard"),
    );
    expect(mockState.setAuthenticatedSession).not.toHaveBeenCalled();
    expect(trackActivationEvent).toHaveBeenCalledWith(
      "activation.organization_created",
      expect.objectContaining({ source: "member" }),
    );
  });

  it("links to skip to the dashboard", async () => {
    render(<OrganizationOnboardingPage />);
    await ready();
    expect(
      screen.getByRole("link", { name: "Skip to dashboard" }),
    ).toHaveAttribute("href", "/dashboard");
  });
});
