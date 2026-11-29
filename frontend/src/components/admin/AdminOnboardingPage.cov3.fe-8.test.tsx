import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminOnboardingPage } from "@/components/admin/AdminOnboardingPage";

const api = vi.hoisted(() => ({
  getOnboardingConfig: vi.fn(),
  patchOnboardingConfig: vi.fn(),
  resetOnboarding: vi.fn(),
}));

vi.mock("@/lib/api/onboarding", () => ({
  getOnboardingConfig: () => api.getOnboardingConfig(),
  patchOnboardingConfig: (data: unknown) => api.patchOnboardingConfig(data),
  resetOnboarding: () => api.resetOnboarding(),
}));

const config = { sample_docs_enabled: false, reset_at: null };

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AdminOnboardingPage />
    </QueryClientProvider>,
  );
}

const resetButton = () =>
  screen.findByRole("button", { name: "Reset onboarding for all users" });

beforeEach(() => {
  vi.clearAllMocks();
  api.getOnboardingConfig.mockResolvedValue(config);
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("AdminOnboardingPage failures and confirmation", () => {
  it("retries a failed configuration load", async () => {
    api.getOnboardingConfig.mockRejectedValueOnce(new Error("Config down"));
    renderPage();
    expect(await screen.findByText("Config down")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Onboarding Settings")).toBeInTheDocument();
    expect(api.getOnboardingConfig).toHaveBeenCalledTimes(2);
  });

  it("does not reset when the confirmation is declined", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    renderPage();
    await userEvent.click(await resetButton());
    expect(window.confirm).toHaveBeenCalledTimes(1);
    expect(api.resetOnboarding).not.toHaveBeenCalled();
  });

  it("shows progress, then the reset error", async () => {
    let fail: (error: Error) => void = () => {};
    api.resetOnboarding.mockReturnValue(
      new Promise((_, reject) => {
        fail = reject;
      }),
    );
    renderPage();
    await userEvent.click(await resetButton());
    expect(
      await screen.findByRole("button", { name: "Resetting…" }),
    ).toBeDisabled();
    fail(new Error("Reset refused"));
    expect(await screen.findByText("Reset refused")).toBeInTheDocument();
    expect(screen.queryByText(/Onboarding reset successfully/)).toBeNull();
  });

  it("shows a failed sample dataset toggle", async () => {
    api.patchOnboardingConfig.mockRejectedValue(new Error("Toggle refused"));
    renderPage();
    const toggle = await screen.findByRole("switch");
    await userEvent.click(toggle);
    expect(await screen.findByText("Toggle refused")).toBeInTheDocument();
    await waitFor(() => expect(toggle).toBeEnabled());
    expect(toggle).toHaveAttribute("aria-checked", "false");
  });
});
