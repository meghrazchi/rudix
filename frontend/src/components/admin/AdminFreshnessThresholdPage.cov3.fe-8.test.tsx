import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminFreshnessThresholdPage } from "@/components/admin/AdminFreshnessThresholdPage";

const api = vi.hoisted(() => ({
  getFreshnessThresholds: vi.fn(),
  patchFreshnessThresholds: vi.fn(),
}));

vi.mock("@/lib/api/freshness-thresholds", () => ({
  getFreshnessThresholds: api.getFreshnessThresholds,
  patchFreshnessThresholds: api.patchFreshnessThresholds,
}));

const policy = {
  organization_id: "org-1",
  warn_stale_after_days: 30,
  warn_unreviewed_after_days: null,
  auto_exclude_deprecated: true,
  auto_exclude_expired: true,
  label: null,
  updated_at: null,
};

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AdminFreshnessThresholdPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.getFreshnessThresholds.mockResolvedValue(policy);
  api.patchFreshnessThresholds.mockResolvedValue(policy);
});

describe("AdminFreshnessThresholdPage inputs", () => {
  it("ignores out-of-range days", async () => {
    renderPage();
    const stale = await screen.findByLabelText("Warn stale after (days)");
    for (const value of ["0", "4000"]) {
      fireEvent.change(stale, { target: { value } });
      expect(stale).toHaveValue(30);
    }
    expect(screen.getByTestId("save-freshness-thresholds")).toBeDisabled();
  });

  it("sends null for a cleared field and hides the confirmation later", async () => {
    renderPage();
    const stale = await screen.findByLabelText("Warn stale after (days)");
    fireEvent.change(stale, { target: { value: "" } });
    fireEvent.click(screen.getByTestId("save-freshness-thresholds"));

    expect(
      await screen.findByText("Freshness thresholds saved."),
    ).toBeInTheDocument();
    expect(api.patchFreshnessThresholds.mock.calls[0][0]).toEqual({
      warn_stale_after_days: null,
      warn_unreviewed_after_days: null,
      auto_exclude_deprecated: true,
      auto_exclude_expired: true,
    });
    await waitFor(
      () =>
        expect(screen.queryByText("Freshness thresholds saved.")).toBeNull(),
      { timeout: 4500 },
    );
  }, 10_000);
});
