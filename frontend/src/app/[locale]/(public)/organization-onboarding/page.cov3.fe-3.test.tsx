import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import OrganizationOnboardingPage from "./page";
import type { SessionState } from "@/lib/auth-session";
import * as onboardingLib from "@/lib/organization-onboarding";

const authState: SessionState = {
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

vi.mock("next/navigation", () => {
  const router = { replace: () => {} };
  return { useRouter: () => router };
});

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: authState,
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));

describe("OrganizationOnboardingPage resumed draft", () => {
  beforeEach(() => {
    vi.spyOn(
      onboardingLib,
      "loadOrganizationOnboardingDraft",
    ).mockResolvedValue({
      workspaceName: "Acme Workspace",
      // the schema makes the allowlist optional
      domainAllowlistText: undefined,
      defaultAccessRole: "viewer",
      allowSelfServeJoin: false,
      invites: [],
    });
  });

  it("reviews a draft without a domain allowlist or invites", async () => {
    render(<OrganizationOnboardingPage />);
    await screen.findByRole("heading", { name: "Organization onboarding" });
    expect(screen.getByLabelText("Workspace name")).toHaveValue(
      "Acme Workspace",
    );

    for (let step = 0; step < 3; step += 1) {
      await userEvent.click(screen.getByRole("button", { name: "Next" }));
    }

    expect(
      await screen.findByText("No domain restrictions configured."),
    ).toBeInTheDocument();
    expect(screen.getByText("Acme Workspace")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Complete setup" }),
    ).toBeInTheDocument();
  });
});
