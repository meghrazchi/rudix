import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { LoginPolicySection } from "@/components/settings/security/LoginPolicySection";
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

const POLICY: LoginPolicy = {
  domain_allowlist: ["example.com"],
  session_timeout_hours: null,
  sso_required: false,
  invite_only: false,
  mfa_required: false,
  mfa_grace_period_days: 7,
  mfa_required_since: null,
};

describe("LoginPolicySection session timeout", () => {
  it("sends no timeout when the served value is blank", async () => {
    // Malformed server data: a blank string instead of a number or null.
    api.getLoginPolicy.mockResolvedValue({
      ...POLICY,
      session_timeout_hours: "",
    });
    api.updateLoginPolicy.mockResolvedValue(POLICY);
    renderWithProviders(
      <LoginPolicySection
        capabilities={CAPABILITIES}
        isAdmin
        changePasswordUrl={null}
      />,
    );
    const save = await screen.findByRole("button", { name: "Save policy" });
    await userEvent.click(save);

    await waitFor(() =>
      expect(api.updateLoginPolicy).toHaveBeenCalledWith(
        expect.objectContaining({ session_timeout_hours: null }),
      ),
    );
  });
});
