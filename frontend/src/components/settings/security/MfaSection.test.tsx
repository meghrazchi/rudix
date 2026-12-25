import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { MfaSection } from "@/components/settings/security/MfaSection";
import { ApiClientError } from "@/lib/api/errors";
import type { MfaStatus } from "@/lib/api/mfa";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  getMfaStatus: vi.fn(),
  startTotpEnrolment: vi.fn(),
  confirmTotpEnrolment: vi.fn(),
  regenerateRecoveryCodes: vi.fn(),
  disableTotp: vi.fn(),
  requestStepUp: vi.fn(),
}));

vi.mock("@/lib/api/mfa", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/mfa")>();
  return {
    ...actual,
    getMfaStatus: () => api.getMfaStatus(),
    startTotpEnrolment: (password: string) => api.startTotpEnrolment(password),
    confirmTotpEnrolment: (code: string) => api.confirmTotpEnrolment(code),
    regenerateRecoveryCodes: () => api.regenerateRecoveryCodes(),
    disableTotp: () => api.disableTotp(),
    requestStepUp: (factor: unknown) => api.requestStepUp(factor),
  };
});

vi.mock("qrcode.react", () => ({
  QRCodeSVG: ({ value }: { value: string }) => (
    <svg data-testid="qr" data-value={value} />
  ),
}));

function status(overrides: Partial<MfaStatus> = {}): MfaStatus {
  return {
    enabled: true,
    enrolled: false,
    pending_enrolment: false,
    factor_type: null,
    confirmed_at: null,
    last_used_at: null,
    recovery_codes_remaining: 0,
    organization_mfa_required: false,
    enrolment_due_at: null,
    step_up_mode: "mfa_enrolled",
    step_up_required: false,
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

const CODES = ["abcde-fghjk", "mnpqr-stvwx"];

async function turnOff() {
  await userEvent.click(screen.getByRole("button", { name: "Turn off" }));
  await userEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", {
      name: "Turn off",
    }),
  );
}

describe("MfaSection (R09-02)", () => {
  beforeEach(() => {
    Object.values(api).forEach((fn) => fn.mockReset());
  });

  it("enrols with a password prompt, QR, secret, and shows codes once", async () => {
    api.getMfaStatus.mockResolvedValue(status());
    api.startTotpEnrolment
      .mockRejectedValueOnce(apiError(400, "invalid_password"))
      .mockResolvedValueOnce({
        secret: "JBSWY3DPEHPK3PXP",
        otpauth_uri:
          "otpauth://totp/Rudix:a@example.com?secret=JBSWY3DPEHPK3PXP",
        expires_in: 600,
      });
    api.confirmTotpEnrolment
      .mockRejectedValueOnce(apiError(400, "invalid_mfa_code"))
      .mockResolvedValueOnce({ recovery_codes: CODES });
    renderWithProviders(<MfaSection />);

    expect(await screen.findByTestId("mfa-status")).toHaveTextContent("Off");
    await userEvent.click(
      screen.getByRole("button", { name: "Set up two-step verification" }),
    );
    await userEvent.type(screen.getByLabelText("Current password"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Password is incorrect.",
    );
    await userEvent.type(screen.getByLabelText("Current password"), "right");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByTestId("mfa-secret")).toHaveTextContent(
      "JBSWY3DPEHPK3PXP",
    );
    expect(await screen.findByTestId("qr")).toBeDefined();
    const codeInput = screen.getByLabelText("Code from your app");
    expect(codeInput.getAttribute("autocomplete")).toBe("one-time-code");
    await userEvent.type(codeInput, "000000");
    await userEvent.click(
      screen.getByRole("button", { name: "Confirm and continue" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "That code did not work.",
    );
    await userEvent.type(codeInput, "123456");
    await userEvent.click(
      screen.getByRole("button", { name: "Confirm and continue" }),
    );

    const codes = await screen.findAllByTestId("mfa-recovery-code");
    expect(codes.map((node) => node.textContent)).toEqual(CODES);
    expect(screen.getByRole("button", { name: "Download .txt" })).toBeDefined();
    await userEvent.click(
      screen.getByRole("button", { name: "I saved my codes" }),
    );
    expect(screen.queryAllByTestId("mfa-recovery-code")).toHaveLength(0);
  });

  it("regenerates codes with a step-up and refuses disable under policy", async () => {
    api.getMfaStatus.mockResolvedValue(
      status({ enrolled: true, recovery_codes_remaining: 7 }),
    );
    api.regenerateRecoveryCodes
      .mockRejectedValueOnce(apiError(403, "step_up_required"))
      .mockResolvedValueOnce({ recovery_codes: CODES });
    api.requestStepUp.mockResolvedValue({
      step_up_token: "tok",
      expires_in: 300,
    });
    api.disableTotp.mockRejectedValue(apiError(409, "mfa_required_by_policy"));
    renderWithProviders(<MfaSection />);

    expect(await screen.findByText("7 recovery codes left")).toBeDefined();
    await turnOff();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Your organization requires two-step verification",
    );

    await userEvent.click(
      screen.getByRole("button", { name: "New recovery codes" }),
    );
    await screen.findByRole("dialog");
    await userEvent.type(
      screen.getByLabelText("Authentication code"),
      "123456",
    );
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() =>
      expect(screen.getAllByTestId("mfa-recovery-code")).toHaveLength(2),
    );
    expect(api.regenerateRecoveryCodes).toHaveBeenCalledTimes(2);
  });

  it("turns MFA off and shows the unavailable and error states", async () => {
    api.getMfaStatus.mockResolvedValueOnce(status({ enrolled: true }));
    api.disableTotp.mockResolvedValue({ disabled: true });
    const view = renderWithProviders(<MfaSection />);
    api.getMfaStatus.mockResolvedValue(status());
    await screen.findByRole("button", { name: "Turn off" });
    await turnOff();
    expect(
      await screen.findByText("Two-step verification is off."),
    ).toBeDefined();
    view.unmount();

    api.getMfaStatus.mockResolvedValue(status({ enabled: false }));
    const second = renderWithProviders(<MfaSection />);
    expect(await screen.findByText(/managed outside Rudix/)).toBeDefined();
    second.unmount();

    api.getMfaStatus.mockRejectedValue(apiError(500, "boom"));
    renderWithProviders(<MfaSection />);
    expect(
      await screen.findByText("Could not load two-step verification status."),
    ).toBeDefined();
  });
});
