import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LoginPolicySection } from "@/components/settings/security/LoginPolicySection";
import { ApiClientError } from "@/lib/api/errors";
import type { LoginPolicy, SecurityCapabilities } from "@/lib/api/security";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  getLoginPolicy: vi.fn(),
  updateLoginPolicy: vi.fn(),
}));

vi.mock("@/lib/api/security", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/security")>();
  return {
    ...actual,
    getLoginPolicy: () => api.getLoginPolicy(),
    updateLoginPolicy: (policy: unknown) => api.updateLoginPolicy(policy),
  };
});

const CAPABILITIES: SecurityCapabilities = {
  sessionsEnabled: false,
  revokeSessionEnabled: false,
  revokeAllSessionsEnabled: false,
  loginPolicyEnabled: true,
  postureEnabled: false,
  auditEnabled: false,
  auditExportEnabled: false,
};

function policy(overrides: Partial<LoginPolicy> = {}): LoginPolicy {
  return {
    domain_allowlist: ["example.com"],
    session_timeout_hours: null,
    sso_required: false,
    invite_only: false,
    mfa_required: false,
    mfa_grace_period_days: 7,
    mfa_required_since: null,
    ...overrides,
  };
}

function apiError(
  status: number,
  code: string,
  userMessage = code,
): ApiClientError {
  return new ApiClientError({
    status,
    code,
    message: code,
    details: null,
    requestId: null,
    userMessage,
    actionMessage: null,
    retryable: false,
  });
}

// Records unhandled rejections, so a test below can check that a failed save
// does not leak one.
const unhandled: unknown[] = [];
const recordUnhandled = (reason: unknown) => {
  unhandled.push(reason);
};
let savedListeners: Array<(...args: unknown[]) => void> = [];

const flush = () => new Promise((resolve) => setTimeout(resolve, 20));

beforeEach(() => {
  unhandled.length = 0;
  savedListeners = process.listeners("unhandledRejection") as Array<
    (...args: unknown[]) => void
  >;
  process.removeAllListeners("unhandledRejection");
  process.on("unhandledRejection", recordUnhandled);
  api.getLoginPolicy.mockReset();
  api.updateLoginPolicy.mockReset();
  api.getLoginPolicy.mockResolvedValue(policy());
});

afterEach(async () => {
  await flush();
  process.removeListener("unhandledRejection", recordUnhandled);
  for (const listener of savedListeners) {
    process.on("unhandledRejection", listener);
  }
});

function renderSection(changePasswordUrl: string | null = null) {
  return renderWithProviders(
    <LoginPolicySection
      capabilities={CAPABILITIES}
      isAdmin
      changePasswordUrl={changePasswordUrl}
    />,
  );
}

const saveButton = () => screen.findByRole("button", { name: "Save policy" });

describe("LoginPolicySection saving", () => {
  it("sends the edited policy and confirms the save", async () => {
    api.updateLoginPolicy.mockResolvedValue(policy());
    renderSection();
    await saveButton();

    const domains = screen.getByLabelText("Domain Allowlist");
    expect(domains).toHaveValue("example.com");
    expect(screen.getByLabelText("Session Timeout")).toHaveValue("24");
    await userEvent.clear(domains);
    await userEvent.type(domains, "a.com, , b.org");
    await userEvent.click(document.getElementById("sec-sso-required")!);
    await userEvent.click(document.getElementById("sec-invite-only")!);
    await userEvent.click(document.getElementById("sec-mfa-required")!);
    expect(document.getElementById("sec-sso-required")).toHaveAttribute(
      "aria-checked",
      "true",
    );
    const grace = screen.getByLabelText("Grace period (days)");
    await userEvent.clear(grace);
    await userEvent.type(grace, "95");
    await userEvent.click(await saveButton());

    expect(await screen.findByText("Login policy saved.")).toBeInTheDocument();
    expect(api.updateLoginPolicy).toHaveBeenCalledWith({
      domain_allowlist: ["a.com", "b.org"],
      session_timeout_hours: 24,
      sso_required: true,
      invite_only: true,
      mfa_required: true,
      // capped at 90 days
      mfa_grace_period_days: 90,
    });
  });

  it("disables the button while the save is in flight", async () => {
    api.updateLoginPolicy.mockReturnValue(new Promise(() => undefined));
    renderSection("https://idp.example.com/password");

    expect(
      screen.getByRole("link", { name: "Change password" }),
    ).toHaveAttribute("href", "https://idp.example.com/password");
    await userEvent.click(await saveButton());

    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("does not submit an invalid grace period", async () => {
    renderSection();
    await saveButton();
    const grace = screen.getByLabelText("Grace period (days)");
    await userEvent.clear(grace);
    await userEvent.type(grace, "100");
    await userEvent.click(await saveButton());
    await flush();

    expect(api.updateLoginPolicy).not.toHaveBeenCalled();
    expect(screen.queryByText("Login policy saved.")).not.toBeInTheDocument();
  });

  it("asks the admin to enrol before requiring MFA", async () => {
    api.updateLoginPolicy.mockRejectedValue(
      apiError(409, "enrol_before_requiring"),
    );
    renderSection();
    await userEvent.click(await saveButton());

    expect(
      await screen.findByText(
        "Set up two-step verification for yourself before requiring it.",
      ),
    ).toBeInTheDocument();
  });

  it("shows the API message for any other failure", async () => {
    api.updateLoginPolicy.mockRejectedValue(
      apiError(500, "boom", "The policy could not be stored."),
    );
    renderSection();
    await userEvent.click(await saveButton());

    expect(
      await screen.findByText("The policy could not be stored."),
    ).toBeInTheDocument();
  });

  it("stays silent when the step-up prompt is cancelled", async () => {
    api.updateLoginPolicy.mockRejectedValue(
      apiError(403, "step_up_required", "Step-up needed."),
    );
    renderSection();
    await userEvent.click(await saveButton());
    await screen.findByRole("dialog");
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));

    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    await flush();
    expect(screen.queryByText("Step-up needed.")).not.toBeInTheDocument();
    expect(screen.queryByText("Login policy saved.")).not.toBeInTheDocument();
    expect(api.updateLoginPolicy).toHaveBeenCalledTimes(1);
  });

  it("does not leak an unhandled rejection on a failed save", async () => {
    api.updateLoginPolicy.mockRejectedValue(apiError(500, "boom", "Nope."));
    renderSection();
    await userEvent.click(await saveButton());
    await screen.findByText("Nope.");
    await flush();

    expect(unhandled).toEqual([]);
  });
});

describe("LoginPolicySection load failures", () => {
  it("offers a retry after a rate limit", async () => {
    api.getLoginPolicy.mockRejectedValueOnce(apiError(429, "rate_limited"));
    renderSection();

    expect(await screen.findByText("Rate limit reached")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await saveButton()).toBeInTheDocument();
    expect(api.getLoginPolicy).toHaveBeenCalledTimes(2);
  });

  it("offers a retry after a generic error", async () => {
    api.getLoginPolicy.mockRejectedValueOnce(
      apiError(500, "boom", "Policy service is down."),
    );
    renderSection();

    expect(
      await screen.findByText("Policy service is down."),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await saveButton()).toBeInTheDocument();
    expect(api.getLoginPolicy).toHaveBeenCalledTimes(2);
  });
});
