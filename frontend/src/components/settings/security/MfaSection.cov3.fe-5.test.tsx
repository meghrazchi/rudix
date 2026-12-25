import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { MfaSection } from "@/components/settings/security/MfaSection";
import { ApiClientError } from "@/lib/api/errors";
import type { MfaStatus } from "@/lib/api/mfa";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  getMfaStatus: vi.fn(),
  startTotpEnrolment: vi.fn(),
  regenerateRecoveryCodes: vi.fn(),
  disableTotp: vi.fn(),
}));

vi.mock("@/lib/api/mfa", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/mfa")>();
  return {
    ...actual,
    getMfaStatus: () => api.getMfaStatus(),
    startTotpEnrolment: (password: string) => api.startTotpEnrolment(password),
    regenerateRecoveryCodes: () => api.regenerateRecoveryCodes(),
    disableTotp: () => api.disableTotp(),
  };
});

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

function apiError(statusCode: number, code: string): ApiClientError {
  return new ApiClientError({
    status: statusCode,
    code,
    message: code,
    details: null,
    requestId: null,
    userMessage: code,
    actionMessage: null,
    retryable: false,
  });
}

beforeEach(() => {
  vi.restoreAllMocks();
  Object.values(api).forEach((fn) => fn.mockReset());
});

describe("MfaSection error handling", () => {
  it.each([
    [new Error("offline"), "That did not work. Please try again."],
    [
      apiError(400, "invalid_or_expired_token"),
      "This sign-in step expired. Sign in again.",
    ],
    [apiError(500, "boom"), "That did not work. Please try again."],
  ])("explains a failed enrolment start (%s)", async (error, message) => {
    api.getMfaStatus.mockResolvedValue(status());
    api.startTotpEnrolment.mockRejectedValue(error);
    renderWithProviders(<MfaSection />);
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Set up two-step verification",
      }),
    );
    await userEvent.type(screen.getByLabelText("Current password"), "secret");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(api.startTotpEnrolment).toHaveBeenCalledWith("secret");
  });

  it("returns to the idle state from the password prompt", async () => {
    api.getMfaStatus.mockResolvedValue(status());
    renderWithProviders(<MfaSection />);
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Set up two-step verification",
      }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByLabelText("Current password")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Set up two-step verification" }),
    ).toBeInTheDocument();
    expect(api.startTotpEnrolment).not.toHaveBeenCalled();
  });

  it("retries loading the status", async () => {
    api.getMfaStatus
      .mockRejectedValueOnce(apiError(500, "boom"))
      .mockResolvedValue(status());
    renderWithProviders(<MfaSection />);
    await userEvent.click(await screen.findByRole("button", { name: "Retry" }));

    expect(await screen.findByTestId("mfa-status")).toHaveTextContent("Off");
    expect(api.getMfaStatus).toHaveBeenCalledTimes(2);
  });

  it("keeps MFA on when the confirmation is declined", async () => {
    api.getMfaStatus.mockResolvedValue(status({ enrolled: true }));
    renderWithProviders(<MfaSection />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Turn off" }),
    );

    expect(screen.getByRole("dialog")).toHaveAccessibleName(
      "Turn off two-step verification for your account?",
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(api.disableTotp).not.toHaveBeenCalled();
  });

  it("shows no error when the step-up prompt is cancelled", async () => {
    api.getMfaStatus.mockResolvedValue(status({ enrolled: true }));
    api.regenerateRecoveryCodes.mockRejectedValue(
      apiError(403, "step_up_required"),
    );
    renderWithProviders(<MfaSection />);
    await userEvent.click(
      await screen.findByRole("button", { name: "New recovery codes" }),
    );
    await screen.findByRole("dialog");
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));

    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "New recovery codes" }),
      ).toBeEnabled(),
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(api.regenerateRecoveryCodes).toHaveBeenCalledTimes(1);
  });
});
