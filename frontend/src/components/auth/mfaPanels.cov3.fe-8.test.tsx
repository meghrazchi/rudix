import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { MfaLoginStep } from "@/components/auth/MfaLoginStep";
import { RecoveryCodesPanel } from "@/components/auth/RecoveryCodesPanel";
import StepUpDialog from "@/components/auth/StepUpDialog";
import { TotpEnrolmentPanel } from "@/components/auth/TotpEnrolmentPanel";
import { ApiClientError } from "@/lib/api/errors";
import type { MfaLoginChallenge } from "@/lib/auth-login";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  verifyMfaChallenge: vi.fn(),
  requestStepUp: vi.fn(),
}));

vi.mock("@/lib/api/mfa", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/mfa")>()),
  verifyMfaChallenge: (...args: unknown[]) => api.verifyMfaChallenge(...args),
  requestStepUp: (...args: unknown[]) => api.requestStepUp(...args),
}));

vi.mock("qrcode.react", () => ({
  QRCodeSVG: () => <svg data-testid="qr" />,
}));

const originalCreate = URL.createObjectURL;
const originalRevoke = URL.revokeObjectURL;

beforeEach(() => {
  api.verifyMfaChallenge.mockReset();
  api.requestStepUp.mockReset();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  URL.createObjectURL = originalCreate;
  URL.revokeObjectURL = originalRevoke;
});

describe("RecoveryCodesPanel", () => {
  it("copies the codes, one per line, and marks success", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    renderWithProviders(
      <RecoveryCodesPanel codes={["aaaaa", "bbbbb"]} onContinue={vi.fn()} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Copy codes" }));
    expect(
      await screen.findByRole("button", { name: "✓ Copy codes" }),
    ).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith("aaaaa\nbbbbb");

    // A later failure removes the success mark.
    writeText.mockRejectedValue(new Error("denied"));
    fireEvent.click(screen.getByRole("button", { name: "✓ Copy codes" }));
    expect(
      await screen.findByRole("button", { name: "Copy codes" }),
    ).toBeInTheDocument();
  });

  it("downloads the codes as a text file and releases the URL", () => {
    URL.createObjectURL = vi.fn(() => "blob:codes");
    URL.revokeObjectURL = vi.fn();
    const clicked: Array<{ href: string; download: string }> = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push({ href: this.href, download: this.download });
    });
    renderWithProviders(
      <RecoveryCodesPanel codes={["aaaaa"]} onContinue={vi.fn()} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Download .txt" }));
    expect(clicked).toEqual([
      { href: "blob:codes", download: "rudix-recovery-codes.txt" },
    ]);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:codes");
  });
});

describe("TotpEnrolmentPanel", () => {
  const enrolment = {
    secret: "JBSWY3DPEHPK3PXP",
    otpauth_uri: "otpauth://totp/Rudix:u?secret=X",
    expires_in: 600,
  };

  it("copies the setup key and reverts when copying fails", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    renderWithProviders(
      <TotpEnrolmentPanel
        enrolment={enrolment}
        pending={false}
        error={null}
        onConfirm={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Copy key" }));
    const copied = await screen.findByRole("button", { name: "Copied" });
    expect(writeText).toHaveBeenCalledWith("JBSWY3DPEHPK3PXP");

    writeText.mockRejectedValue(new Error("denied"));
    fireEvent.click(copied);
    expect(
      await screen.findByRole("button", { name: "Copy key" }),
    ).toBeInTheDocument();
  });
});

describe("MfaLoginStep generic failures", () => {
  const challenge: MfaLoginChallenge = {
    challengeToken: "challenge-token-1",
    methods: ["totp", "recovery_code"],
    expiresIn: 300,
    enrolmentRequired: false,
    email: "user@example.com",
  };

  it.each([
    ["a network exception", new Error("offline")],
    [
      "an unrecognised API error",
      new ApiClientError({
        status: 500,
        code: "unknown_error",
        message: "boom",
        details: null,
        requestId: null,
        userMessage: "boom",
        actionMessage: null,
        retryable: false,
      }),
    ],
  ])("shows a general message for %s", async (_label, failure) => {
    api.verifyMfaChallenge.mockRejectedValue(failure);
    const onSession = vi.fn();
    renderWithProviders(
      <MfaLoginStep
        challenge={challenge}
        onSession={onSession}
        onRestart={vi.fn()}
      />,
    );
    const input = screen.getByLabelText("Authentication code");
    fireEvent.change(input, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Verify" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Verification failed. Please try again.",
    );
    expect(input).toHaveValue("");
    expect(onSession).not.toHaveBeenCalled();
  });

  it("toggles back from the recovery code to the authenticator", () => {
    renderWithProviders(
      <MfaLoginStep
        challenge={challenge}
        onSession={vi.fn()}
        onRestart={vi.fn()}
      />,
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Use a recovery code instead" }),
    );
    fireEvent.change(screen.getByLabelText("Recovery code"), {
      target: { value: "abc" },
    });
    fireEvent.click(
      screen.getByRole("button", {
        name: "Use your authenticator app instead",
      }),
    );
    expect(screen.getByLabelText("Authentication code")).toHaveValue("");
  });
});

describe("StepUpDialog", () => {
  it("cancels with Escape", () => {
    const onDone = vi.fn();
    renderWithProviders(<StepUpDialog onDone={onDone} />);
    act(() => {
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    });
    expect(onDone).toHaveBeenCalledWith(null);
  });

  it("treats an unexpected failure as a wrong code and stays open", async () => {
    api.requestStepUp.mockRejectedValue(new Error("offline"));
    const onDone = vi.fn();
    renderWithProviders(<StepUpDialog onDone={onDone} />);
    const input = screen.getByLabelText("Authentication code");
    fireEvent.change(input, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "That code did not work. Try again.",
    );
    await waitFor(() => expect(input).toHaveValue(""));
    expect(screen.getByRole("button", { name: "Confirm" })).toBeEnabled();
    expect(onDone).not.toHaveBeenCalled();
  });
});
