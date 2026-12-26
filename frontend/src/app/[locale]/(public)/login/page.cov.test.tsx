import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import LoginPage from "./page";
import * as authLogin from "@/lib/auth-login";
import type { SessionState } from "@/lib/auth-session";

const mockState = vi.hoisted(() => {
  let release: () => void = () => {};
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  return {
    replace: vi.fn(),
    push: vi.fn(),
    suspendSearchParams: false,
    pending: new Promise<never>(() => {}),
    authState: { status: "unauthenticated", session: null } as SessionState,
    setAuthenticatedSession: vi.fn(),
    clearBoundaryEvent: vi.fn(),
    gate,
    release,
  };
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: mockState.replace,
    push: mockState.push,
  }),
  useSearchParams: () => {
    if (mockState.suspendSearchParams) {
      throw mockState.pending;
    }
    return { get: () => null };
  },
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: mockState.authState,
    setAuthenticatedSession: mockState.setAuthenticatedSession,
    signOut: vi.fn(),
    boundaryMessageKey: null,
    clearBoundaryEvent: mockState.clearBoundaryEvent,
  }),
}));

// The MFA step is lazy-loaded; hold the import so the Suspense fallback shows.
vi.mock("@/components/auth/MfaLoginStep", async () => {
  await mockState.gate;
  return {
    MfaLoginStep: ({ onRestart }: { onRestart: () => void }) => (
      <button type="button" onClick={onRestart}>
        mfa-step
      </button>
    ),
  };
});

const assign = vi.fn();

describe("LoginPage coverage", () => {
  beforeEach(() => {
    mockState.replace.mockReset();
    mockState.push.mockReset();
    mockState.setAuthenticatedSession.mockReset();
    mockState.suspendSearchParams = false;
    mockState.authState = { status: "unauthenticated", session: null };
    assign.mockReset();
    vi.stubGlobal("location", { ...window.location, assign });
    vi.spyOn(authLogin, "getSsoStartHref").mockReturnValue(null);
    vi.spyOn(authLogin, "getForgotPasswordHref").mockReturnValue(null);
    vi.spyOn(authLogin, "getLoginProviderLabel").mockReturnValue("Okta");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("shows the loading fallback while search params suspend", () => {
    mockState.suspendSearchParams = true;
    render(<LoginPage />);
    expect(screen.getByText("Loading sign-in...")).toBeInTheDocument();
    expect(screen.queryByLabelText("Email")).not.toBeInTheDocument();
  });

  it("shows a loading fallback for the lazy MFA step, then the step", async () => {
    vi.spyOn(authLogin, "startLogin").mockResolvedValueOnce({
      kind: "mfa",
      challenge: {
        challengeToken: "c1",
        methods: ["totp"],
        expiresIn: 300,
        enrolmentRequired: false,
        email: "user@example.com",
      },
    });
    render(<LoginPage />);
    await userEvent.type(screen.getByLabelText("Email"), "user@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "password123");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByText("Loading sign-in...")).toBeInTheDocument();
    mockState.release();
    await userEvent.click(
      await screen.findByRole("button", { name: "mfa-step" }),
    );
    expect(screen.getByLabelText("Password")).toBeInTheDocument();
  });

  it("offers SSO when the email domain has it and redirects on click", async () => {
    const discover = vi
      .spyOn(authLogin, "discoverSSOForEmail")
      .mockResolvedValue({
        status: "found",
        redirectUrl: "https://idp.example.com/start",
        domain: "example.com",
        ssoType: "saml",
      });
    render(<LoginPage />);
    const email = screen.getByLabelText("Email");
    await userEvent.type(email, "user@example.com");
    await userEvent.tab();

    expect(
      await screen.findByText(/example\.com/, { selector: "p.font-semibold" }),
    ).toBeInTheDocument();
    expect(discover).toHaveBeenCalledWith("user@example.com");
    await userEvent.click(
      screen.getByRole("button", { name: "Continue with SSO" }),
    );
    expect(assign).toHaveBeenCalledWith("https://idp.example.com/start");
  });

  it("skips discovery for blank or non-email input", async () => {
    const discover = vi.spyOn(authLogin, "discoverSSOForEmail");
    render(<LoginPage />);
    const email = screen.getByLabelText("Email");
    await userEvent.click(email);
    await userEvent.tab();
    await userEvent.type(email, "not-an-email");
    await userEvent.tab();
    expect(discover).not.toHaveBeenCalled();
  });

  it("starts provider SSO via a hard redirect for absolute URLs", async () => {
    vi.spyOn(authLogin, "getSsoStartHref").mockReturnValue(
      "https://idp.example.com/sso",
    );
    render(<LoginPage />);
    await userEvent.click(
      screen.getByRole("button", { name: /Continue with Okta/ }),
    );
    expect(assign).toHaveBeenCalledWith("https://idp.example.com/sso");
    expect(mockState.push).not.toHaveBeenCalled();
  });

  it("starts provider SSO via the router for relative URLs", async () => {
    vi.spyOn(authLogin, "getSsoStartHref").mockReturnValue("/sso/start");
    render(<LoginPage />);
    await userEvent.click(
      screen.getByRole("button", { name: /Continue with Okta/ }),
    );
    expect(mockState.push).toHaveBeenCalledWith("/sso/start");
    expect(assign).not.toHaveBeenCalled();
  });

  it("falls back to the generic message when the error has no safe message", async () => {
    vi.spyOn(authLogin, "startLogin").mockRejectedValueOnce(new Error("boom"));
    render(<LoginPage />);
    await userEvent.type(screen.getByLabelText("Email"), "user@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "password123");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    const alert = await screen.findByRole("alert");
    expect(alert).not.toHaveTextContent("boom");
    expect(alert.textContent?.length).toBeGreaterThan(0);
  });

  it("ignores a blank safe message and shows the generic fallback", async () => {
    vi.spyOn(authLogin, "startLogin").mockRejectedValueOnce({
      safeMessage: "   ",
    });
    render(<LoginPage />);
    await userEvent.type(screen.getByLabelText("Email"), "user@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "password123");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent?.trim().length).toBeGreaterThan(0);
  });

  it("disables submit while the session is loading", () => {
    mockState.authState = { status: "loading", session: null } as SessionState;
    render(<LoginPage />);
    expect(screen.getByRole("button", { name: "Sign in" })).toBeDisabled();
  });

  it("shows the sending state while the verification email is resent", async () => {
    vi.spyOn(authLogin, "startLogin").mockRejectedValueOnce(
      new authLogin.LoginFlowError("email_not_verified", "unverified"),
    );
    const accountApi = await import("@/lib/api/auth-account");
    let finish: () => void = () => {};
    vi.spyOn(accountApi, "resendVerificationEmail").mockReturnValue(
      new Promise<void>((resolve) => {
        finish = resolve;
      }) as never,
    );
    render(<LoginPage />);
    await userEvent.type(screen.getByLabelText("Email"), "user@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "password123");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Send a new confirmation link",
      }),
    );
    const sending = await screen.findByRole("button", { name: /Sending/ });
    expect(sending).toBeDisabled();
    finish();
    await waitFor(() => expect(screen.getByRole("status")).toBeInTheDocument());
  });

  it("still opens the app when the first page cannot be worked out", async () => {
    const landing = await import("@/lib/navigation/landing");
    vi.spyOn(landing, "resolveSignedInTarget").mockRejectedValue(
      new Error("offline"),
    );
    mockState.authState = {
      status: "authenticated",
      session: {
        userId: "user-1",
        email: "user@example.com",
        role: "member",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-1",
      },
    };
    render(<LoginPage />);
    await waitFor(() =>
      expect(mockState.replace).toHaveBeenCalledWith("/chat"),
    );
  });
});
