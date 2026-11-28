import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiClientError } from "@/lib/api/errors";

const api = vi.hoisted(() => ({
  requestPasswordReset: vi.fn(),
  resendVerificationEmail: vi.fn(),
  resetPassword: vi.fn(),
  verifyEmail: vi.fn(),
}));

vi.mock("@/lib/api/auth-account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/auth-account")>()),
  ...api,
}));

import ForgotPasswordPage from "@/app/[locale]/(public)/(account)/forgot-password/page";
import ResetPasswordPage from "@/app/[locale]/(public)/(account)/reset-password/page";
import VerifyEmailPage from "@/app/[locale]/(public)/(account)/verify-email/page";

function apiError(
  status: number,
  details: Record<string, unknown>,
  requestId: string | null = "req-9",
): ApiClientError {
  return new ApiClientError({
    status,
    code: String(details.code ?? "error"),
    message: "failed",
    details,
    requestId,
    userMessage: "failed",
    actionMessage: null,
    retryable: false,
  });
}

function setHash(hash: string) {
  window.history.replaceState(null, "", `/en/page${hash}`);
}

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset();
  setHash("");
});

describe("forgot-password page", () => {
  it("validates, then shows the same confirmation for any address", async () => {
    api.requestPasswordReset.mockResolvedValue({ accepted: true });
    render(<ForgotPasswordPage />);
    await userEvent.click(
      screen.getByRole("button", { name: "Send reset link" }),
    );
    expect(await screen.findByText("Email is required")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Email"), "not-an-email");
    await userEvent.click(
      screen.getByRole("button", { name: "Send reset link" }),
    );
    expect(
      await screen.findByText("Enter a valid email address"),
    ).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("Email"));
    await userEvent.type(screen.getByLabelText("Email"), "me@example.com");
    await userEvent.click(
      screen.getByRole("button", { name: "Send reset link" }),
    );
    expect(await screen.findByText("Check your inbox")).toBeInTheDocument();
    expect(api.requestPasswordReset).toHaveBeenCalledWith("me@example.com");
  });

  it("shows the retry time on 429 and the request id on other errors", async () => {
    api.requestPasswordReset
      .mockRejectedValueOnce(
        apiError(429, {
          code: "rate_limit_exceeded",
          retry_after_seconds: 30,
        }),
      )
      .mockRejectedValueOnce(apiError(500, { code: "internal" }, "req-500"));
    render(<ForgotPasswordPage />);
    await userEvent.type(screen.getByLabelText("Email"), "me@example.com");
    await userEvent.click(
      screen.getByRole("button", { name: "Send reset link" }),
    );
    expect(
      await screen.findByText("Too many attempts. Try again in 30 seconds."),
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: "Send reset link" }),
    );
    expect(
      await screen.findByText("Something went wrong. Please try again."),
    ).toBeInTheDocument();
    expect(screen.getByText("Reference: req-500")).toBeInTheDocument();
  });
});

describe("reset-password page", () => {
  it("reads the token from the fragment, removes it, and resets", async () => {
    setHash("#token=raw-reset-token");
    api.resetPassword.mockResolvedValue({ reset: true });
    render(<ResetPasswordPage />);
    const password = await screen.findByLabelText("New password");
    expect(window.location.hash).toBe("");
    expect(window.location.href).not.toContain("raw-reset-token");

    await userEvent.type(password, "brand-new-pass");
    await userEvent.type(
      screen.getByLabelText("Confirm new password"),
      "different-pass",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Set new password" }),
    );
    expect(
      await screen.findByText("Passwords do not match"),
    ).toBeInTheDocument();

    await userEvent.clear(screen.getByLabelText("Confirm new password"));
    await userEvent.type(
      screen.getByLabelText("Confirm new password"),
      "brand-new-pass",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Set new password" }),
    );
    expect(await screen.findByText("Password changed")).toBeInTheDocument();
    expect(api.resetPassword).toHaveBeenCalledWith(
      "raw-reset-token",
      "brand-new-pass",
    );
  });

  it("lists policy violations and keeps the form", async () => {
    setHash("#token=t1");
    api.resetPassword.mockRejectedValue(
      apiError(422, {
        code: "password_policy_failed",
        violations: ["breached", "matches_email"],
      }),
    );
    render(<ResetPasswordPage />);
    await userEvent.type(
      await screen.findByLabelText("New password"),
      "pw-12345678",
    );
    await userEvent.type(
      screen.getByLabelText("Confirm new password"),
      "pw-12345678",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Set new password" }),
    );
    expect(
      await screen.findByText("It is a commonly used password."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("It must not be your email address."),
    ).toBeInTheDocument();
  });

  it("shows the invalid link state for a rejected token or no token", async () => {
    setHash("#token=expired");
    api.resetPassword.mockRejectedValue(
      apiError(400, { code: "invalid_or_expired_token" }),
    );
    const { unmount } = render(<ResetPasswordPage />);
    await userEvent.type(
      await screen.findByLabelText("New password"),
      "pw-12345678",
    );
    await userEvent.type(
      screen.getByLabelText("Confirm new password"),
      "pw-12345678",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Set new password" }),
    );
    expect(
      await screen.findByText("This link no longer works"),
    ).toBeInTheDocument();
    unmount();

    setHash("");
    render(<ResetPasswordPage />);
    expect(
      await screen.findByRole("link", { name: "Request a new link" }),
    ).toHaveAttribute("href", "/forgot-password");
  });

  it("shows the rate-limit notice", async () => {
    setHash("#token=t2");
    api.resetPassword.mockRejectedValue(
      apiError(429, { code: "rate_limit_exceeded" }),
    );
    render(<ResetPasswordPage />);
    await userEvent.type(
      await screen.findByLabelText("New password"),
      "pw-12345678",
    );
    await userEvent.type(
      screen.getByLabelText("Confirm new password"),
      "pw-12345678",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Set new password" }),
    );
    expect(
      await screen.findByText(
        "Too many attempts. Please wait a little and try again.",
      ),
    ).toBeInTheDocument();
  });
});

describe("verify-email page", () => {
  it("submits the fragment token once and confirms", async () => {
    setHash("#token=verify-me");
    api.verifyEmail.mockResolvedValue({ verified: true });
    render(<VerifyEmailPage />);
    expect(
      await screen.findByText("Email address confirmed"),
    ).toBeInTheDocument();
    expect(api.verifyEmail).toHaveBeenCalledTimes(1);
    expect(api.verifyEmail).toHaveBeenCalledWith("verify-me");
    expect(window.location.href).not.toContain("verify-me");
  });

  it("offers a new link when the token is rejected", async () => {
    setHash("#token=old");
    api.verifyEmail.mockRejectedValue(
      apiError(400, { code: "invalid_or_expired_token" }),
    );
    api.resendVerificationEmail.mockResolvedValue({ accepted: true });
    render(<VerifyEmailPage />);
    expect(
      await screen.findByText("This link no longer works"),
    ).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Email"), "me@example.com");
    await userEvent.click(
      screen.getByRole("button", { name: "Send a new link" }),
    );
    expect(
      await screen.findByText(
        "If the address needs confirming, a new link is on its way.",
      ),
    ).toBeInTheDocument();
  });

  it("handles a missing token and generic errors", async () => {
    const { unmount } = render(<VerifyEmailPage />);
    expect(
      await screen.findByText("No confirmation link found"),
    ).toBeInTheDocument();
    unmount();

    setHash("#token=x");
    api.verifyEmail.mockRejectedValue(apiError(503, { code: "down" }, "rid-1"));
    render(<VerifyEmailPage />);
    await waitFor(() =>
      expect(screen.getByText("Reference: rid-1")).toBeInTheDocument(),
    );
  });

  it("shows resend errors", async () => {
    setHash("");
    api.resendVerificationEmail.mockRejectedValue(
      apiError(429, { code: "rate_limit_exceeded", retry_after_seconds: 5 }),
    );
    render(<VerifyEmailPage />);
    await userEvent.type(
      await screen.findByLabelText("Email"),
      "me@example.com",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Send a new link" }),
    );
    expect(
      await screen.findByText("Too many attempts. Try again in 5 seconds."),
    ).toBeInTheDocument();
  });
});
