import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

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

describe("OrganizationOnboardingPage review", () => {
  it("shows a dash when the name was cleared while the step validated", async () => {
    vi.spyOn(
      onboardingLib,
      "loadOrganizationOnboardingDraft",
    ).mockResolvedValue(null);
    render(<OrganizationOnboardingPage />);
    const name = await screen.findByLabelText("Workspace name");
    await userEvent.type(name, "Acme Workspace");

    // Both events land before the asynchronous validation settles.
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.change(name, { target: { value: "" } });

    await screen.findByLabelText("Default access role");
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("Initial invites");
    await userEvent.click(screen.getByRole("button", { name: "Next" }));

    expect(
      await screen.findByRole("button", { name: "Complete setup" }),
    ).toBeInTheDocument();
    expect(screen.getByText("-")).toBeInTheDocument();
  });
});
