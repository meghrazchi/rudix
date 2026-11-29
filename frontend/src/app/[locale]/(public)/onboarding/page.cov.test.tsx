import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { SessionState } from "@/lib/auth-session";

import OnboardingPage from "./page";

const mockState = vi.hoisted(() => ({
  replace: vi.fn(),
  authState: { status: "loading", session: null } as SessionState,
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mockState.replace }),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: mockState.authState }),
}));

describe("OnboardingPage redirect shim", () => {
  beforeEach(() => {
    mockState.replace.mockReset();
  });

  it("shows the redirecting message and does not navigate while loading", () => {
    mockState.authState = { status: "loading", session: null } as SessionState;
    render(<OnboardingPage />);
    expect(
      screen.getByRole("heading", {
        name: "Redirecting to organization onboarding",
      }),
    ).toBeInTheDocument();
    expect(mockState.replace).not.toHaveBeenCalled();
  });

  it("sends signed-out users to login with the onboarding target", () => {
    mockState.authState = {
      status: "unauthenticated",
      session: null,
    } as SessionState;
    render(<OnboardingPage />);
    expect(mockState.replace).toHaveBeenCalledTimes(1);
    expect(mockState.replace).toHaveBeenCalledWith(
      "/login?next=%2Forganization-onboarding",
    );
  });

  it("sends authenticated users straight to organization onboarding", () => {
    mockState.authState = {
      status: "authenticated",
      session: { accessToken: "t" },
    } as unknown as SessionState;
    render(<OnboardingPage />);
    expect(mockState.replace).toHaveBeenCalledTimes(1);
    expect(mockState.replace).toHaveBeenCalledWith("/organization-onboarding");
  });
});
