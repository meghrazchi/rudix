import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import LoginPage from "./page";
import * as authAccount from "@/lib/api/auth-account";
import * as authLogin from "@/lib/auth-login";
import type { SessionState } from "@/lib/auth-session";

const mockState = vi.hoisted(() => ({
  replace: vi.fn(),
  push: vi.fn(),
  nextPath: "/documents",
  reason: null as string | null,
  boundaryMessage: null as string | null,
  authState: { status: "unauthenticated", session: null } as SessionState,
  setAuthenticatedSession: vi.fn(),
  clearBoundaryEvent: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: mockState.replace,
    push: mockState.push,
  }),
  useSearchParams: () => ({
    get: (key: string) => {
      if (key === "next") {
        return mockState.nextPath;
      }
      if (key === "reason") {
        return mockState.reason;
      }
      return null;
    },
  }),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: mockState.authState,
    setAuthenticatedSession: mockState.setAuthenticatedSession,
    signOut: vi.fn(),
    boundaryMessage: mockState.boundaryMessage,
    clearBoundaryEvent: mockState.clearBoundaryEvent,
  }),
}));

describe("LoginPage", () => {
  beforeEach(() => {
    mockState.replace.mockReset();
    mockState.push.mockReset();
    mockState.setAuthenticatedSession.mockReset();
    mockState.clearBoundaryEvent.mockReset();
    mockState.nextPath = "/documents";
    mockState.reason = null;
    mockState.boundaryMessage = null;
    mockState.authState = { status: "unauthenticated", session: null };

    vi.spyOn(authLogin, "getAuthClientConfig").mockReturnValue({
      providerName: null,
      loginUrl: null,
      ssoUrl: null,
      forgotPasswordUrl: null,
      localFallbackEnabled: true,
      localFallbackPassword: null,
      defaultOrganizationId: "demo-org-001",
      defaultOrganizationName: "Demo Organization",
      defaultRole: "member",
      defaultUserId: "demo-user-001",
      defaultAccessToken: null,
    });
    vi.spyOn(authLogin, "getSsoStartHref").mockReturnValue(null);
    vi.spyOn(authLogin, "getForgotPasswordHref").mockReturnValue(null);
    vi.spyOn(authLogin, "getLoginProviderLabel").mockReturnValue("SSO");
  });

  it("shows validation errors when email/password are invalid", async () => {
    const startSpy = vi.spyOn(authLogin, "startLogin");
    render(<LoginPage />);

    await userEvent.type(screen.getByLabelText("Email"), "invalid-email");
    await userEvent.type(screen.getByLabelText("Password"), "short");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(
      await screen.findByText("Enter a valid email address"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Password must be at least 8 characters"),
    ).toBeInTheDocument();
    expect(startSpy).not.toHaveBeenCalled();
  });

  it("shows the second-factor step when login asks for MFA", async () => {
    vi.spyOn(authLogin, "startLogin").mockResolvedValueOnce({
      kind: "mfa",
      challenge: {
        challengeToken: "challenge-1",
        methods: ["totp", "recovery_code"],
        expiresIn: 300,
        enrolmentRequired: false,
        email: "user@example.com",
      },
    });
    render(<LoginPage />);
    await userEvent.type(screen.getByLabelText("Email"), "user@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "password123");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(
      await screen.findByRole("heading", { name: "Two-step verification" }),
    ).toBeDefined();
    expect(mockState.setAuthenticatedSession).not.toHaveBeenCalled();
    await userEvent.click(
      screen.getByRole("button", { name: "Back to sign in" }),
    );
    expect(screen.getByLabelText("Password")).toBeDefined();
  });

  it("submits valid credentials and redirects to requested page", async () => {
    const session = {
      userId: "user-1",
      email: "user@example.com",
      role: "member" as const,
      organizationId: "org-1",
      organizationName: "Org One",
      accessToken: "token-1",
    };

    vi.spyOn(authLogin, "startLogin").mockResolvedValueOnce({
      kind: "session",
      session,
      mfaEnrolmentDueAt: null,
    });

    // The page leaves once the provider reports the session.
    mockState.setAuthenticatedSession.mockImplementation((next) => {
      mockState.authState = { status: "authenticated", session: next };
    });

    render(<LoginPage />);

    await userEvent.type(screen.getByLabelText("Email"), "user@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "password123");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(authLogin.startLogin).toHaveBeenCalledWith({
        email: "user@example.com",
        password: "password123",
      });
    });
    expect(mockState.setAuthenticatedSession).toHaveBeenCalledWith(session);
    await waitFor(() =>
      expect(mockState.replace).toHaveBeenCalledWith("/documents"),
    );
  });

  it("shows safe error message for failed sign-in", async () => {
    vi.spyOn(authLogin, "startLogin").mockRejectedValueOnce(
      new authLogin.LoginFlowError(
        "invalid_credentials",
        "Invalid email or password.",
      ),
    );

    render(<LoginPage />);

    await userEvent.type(screen.getByLabelText("Email"), "user@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "password123");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Invalid email or password.",
    );
  });

  it("redirects authenticated users away from login", async () => {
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

    await waitFor(() => {
      expect(mockState.replace).toHaveBeenCalledWith("/documents");
    });
  });

  it("redirects authenticated users without organization to onboarding", async () => {
    mockState.authState = {
      status: "authenticated",
      session: {
        userId: "user-2",
        email: "new@example.com",
        role: "member",
        organizationId: null,
        organizationName: null,
        accessToken: null,
      },
    };

    render(<LoginPage />);

    await waitFor(() => {
      expect(mockState.replace).toHaveBeenCalledWith(
        "/organization-onboarding",
      );
    });
  });

  it("is keyboard accessible with labels and tab flow", async () => {
    render(<LoginPage />);

    const emailInput = screen.getByLabelText("Email");
    const passwordInput = screen.getByLabelText("Password");
    const submitButton = screen.getByRole("button", { name: "Sign in" });

    expect(emailInput).toBeInTheDocument();
    expect(passwordInput).toBeInTheDocument();
    expect(submitButton).toBeInTheDocument();

    await userEvent.tab();
    expect(emailInput).toHaveFocus();

    await userEvent.tab();
    expect(passwordInput).toHaveFocus();

    for (
      let attempts = 0;
      attempts < 10 && document.activeElement !== submitButton;
      attempts += 1
    ) {
      await userEvent.tab();
    }
    expect(submitButton).toHaveFocus();
  });

  it("shows session-expired notice from login reason query", async () => {
    mockState.reason = "session_expired";
    render(<LoginPage />);

    expect(
      await screen.findByText("Your session expired. Sign in again."),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(mockState.clearBoundaryEvent).toHaveBeenCalled();
    });
  });
  it("links to the built-in forgot-password page unless overridden", async () => {
    const { unmount } = render(<LoginPage />);
    expect(
      screen.getByRole("link", { name: "Forgot password?" }),
    ).toHaveAttribute("href", "/forgot-password");
    unmount();

    vi.spyOn(authLogin, "getForgotPasswordHref").mockReturnValue(
      "https://idp.example.com/reset",
    );
    render(<LoginPage />);
    expect(
      screen.getByRole("link", { name: "Forgot password?" }),
    ).toHaveAttribute("href", "https://idp.example.com/reset");
  });

  it("offers a new confirmation link on email_not_verified", async () => {
    vi.spyOn(authLogin, "startLogin").mockRejectedValueOnce(
      new authLogin.LoginFlowError(
        "email_not_verified",
        "Confirm your email address before signing in.",
      ),
    );
    const resend = vi
      .spyOn(authAccount, "resendVerificationEmail")
      .mockRejectedValueOnce(new Error("rate limited"));
    render(<LoginPage />);

    await userEvent.type(screen.getByLabelText("Email"), "user@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "password123");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(
      await screen.findByText(
        "Confirm your email address before signing in. We can send you a new confirmation link.",
      ),
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: "Send a new confirmation link" }),
    );
    expect(
      await screen.findByText(
        "If the address needs confirming, a new link is on its way. Check your inbox.",
      ),
    ).toBeInTheDocument();
    expect(resend).toHaveBeenCalledWith("user@example.com");
    expect(mockState.replace).not.toHaveBeenCalled();
  });
});
