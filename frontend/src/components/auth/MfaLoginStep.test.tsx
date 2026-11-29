import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { MfaLoginStep } from "@/components/auth/MfaLoginStep";
import { ApiClientError } from "@/lib/api/errors";
import type { MfaLoginChallenge } from "@/lib/auth-login";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  verifyMfaChallenge: vi.fn(),
  startLoginEnrolment: vi.fn(),
  confirmLoginEnrolment: vi.fn(),
}));

vi.mock("@/lib/api/mfa", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/mfa")>();
  return {
    ...actual,
    verifyMfaChallenge: (...args: unknown[]) => api.verifyMfaChallenge(...args),
    startLoginEnrolment: (...args: unknown[]) =>
      api.startLoginEnrolment(...args),
    confirmLoginEnrolment: (...args: unknown[]) =>
      api.confirmLoginEnrolment(...args),
  };
});

vi.mock("qrcode.react", () => ({
  QRCodeSVG: () => <svg data-testid="qr" />,
}));

const SESSION_BODY = {
  access_token: "access-1",
  token_type: "bearer",
  expires_in: 900,
  user_id: "user-1",
  email: "user@example.com",
  role: "member",
  organization_id: "org-1",
  organization_name: "Org",
  session_id: "s-1",
  mfa_required: false,
};

function challenge(
  overrides: Partial<MfaLoginChallenge> = {},
): MfaLoginChallenge {
  return {
    challengeToken: "challenge-token-1",
    methods: ["totp", "recovery_code"],
    expiresIn: 300,
    enrolmentRequired: false,
    email: "user@example.com",
    ...overrides,
  };
}

function apiError(status: number, code: string): ApiClientError {
  return new ApiClientError({
    status,
    code,
    message: code,
    details: null,
    requestId: null,
    userMessage: code,
    actionMessage: null,
    retryable: false,
  });
}

describe("MfaLoginStep (R09-02)", () => {
  beforeEach(() => {
    Object.values(api).forEach((fn) => fn.mockReset());
    vi.stubEnv("NEXT_PUBLIC_AUTH_PROVIDER", "app");
  });

  it("verifies a TOTP code with one-time-code hints", async () => {
    api.verifyMfaChallenge
      .mockRejectedValueOnce(apiError(400, "invalid_mfa_code"))
      .mockResolvedValueOnce(SESSION_BODY);
    const onSession = vi.fn();
    renderWithProviders(
      <MfaLoginStep
        challenge={challenge()}
        onSession={onSession}
        onRestart={vi.fn()}
      />,
    );
    const input = screen.getByLabelText("Authentication code");
    expect(input.getAttribute("inputmode")).toBe("numeric");
    expect(input.getAttribute("autocomplete")).toBe("one-time-code");

    await userEvent.type(input, "12");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));
    expect(screen.getByRole("alert")).toHaveTextContent("did not work");
    expect(api.verifyMfaChallenge).not.toHaveBeenCalled();

    await userEvent.clear(input);
    await userEvent.type(input, "000000");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));
    await waitFor(() =>
      expect(api.verifyMfaChallenge).toHaveBeenCalledTimes(1),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("did not work");

    await userEvent.type(input, "123456");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));
    await waitFor(() => expect(onSession).toHaveBeenCalledTimes(1));
    expect(api.verifyMfaChallenge).toHaveBeenLastCalledWith(
      "challenge-token-1",
      { code: "123456" },
    );
    expect(onSession.mock.calls[0][0]).toMatchObject({
      userId: "user-1",
      accessToken: "access-1",
    });
  });

  it("switches to a recovery code and reports an expired step", async () => {
    api.verifyMfaChallenge.mockRejectedValue(
      apiError(400, "invalid_or_expired_token"),
    );
    const onRestart = vi.fn();
    renderWithProviders(
      <MfaLoginStep
        challenge={challenge()}
        onSession={vi.fn()}
        onRestart={onRestart}
      />,
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Use a recovery code instead" }),
    );
    const input = screen.getByLabelText("Recovery code");
    expect(input.getAttribute("autocomplete")).toBe("off");
    await userEvent.type(input, "abcde-fghjk");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("expired");
    expect(api.verifyMfaChallenge).toHaveBeenCalledWith("challenge-token-1", {
      recoveryCode: "abcde-fghjk",
    });
    await userEvent.click(
      screen.getByRole("button", { name: "Back to sign in" }),
    );
    expect(onRestart).toHaveBeenCalled();
  });

  it("enrols when the organisation requires it and shows recovery codes", async () => {
    api.startLoginEnrolment
      .mockRejectedValueOnce(apiError(423, "account_locked"))
      .mockResolvedValueOnce({
        secret: "JBSWY3DPEHPK3PXP",
        otpauth_uri: "otpauth://totp/Rudix:user@example.com?secret=X",
        expires_in: 600,
      });
    api.confirmLoginEnrolment.mockResolvedValue({
      ...SESSION_BODY,
      recovery_codes: ["abcde-fghjk"],
    });
    const onSession = vi.fn();
    renderWithProviders(
      <MfaLoginStep
        challenge={challenge({ enrolmentRequired: true, methods: ["totp"] })}
        onSession={onSession}
        onRestart={vi.fn()}
      />,
    );
    expect(
      screen.getByRole("heading", { name: "Set up two-step verification" }),
    ).toBeDefined();
    await userEvent.click(screen.getByRole("button", { name: "Start setup" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("locked");
    await userEvent.click(screen.getByRole("button", { name: "Start setup" }));
    await userEvent.type(
      await screen.findByLabelText("Code from your app"),
      "123456",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Confirm and continue" }),
    );
    expect(await screen.findByTestId("mfa-recovery-code")).toHaveTextContent(
      "abcde-fghjk",
    );
    expect(onSession).not.toHaveBeenCalled();
    await userEvent.click(
      screen.getByRole("button", { name: "I saved my codes" }),
    );
    expect(onSession).toHaveBeenCalledTimes(1);
  });
});
