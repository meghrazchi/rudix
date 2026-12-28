import { onlineManager } from "@tanstack/react-query";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PaymentsSection } from "@/components/settings/billing/PaymentsSection";
import { queryKeys } from "@/lib/api/query";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  getBillingSubscription: vi.fn(),
  getBillingPlans: vi.fn(),
  createCheckoutSession: vi.fn(),
}));

vi.mock("@/lib/api/billing", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/billing")>()),
  getBillingSubscription: () => api.getBillingSubscription(),
  getBillingPlans: () => api.getBillingPlans(),
  createCheckoutSession: (...a: unknown[]) => api.createCheckoutSession(...a),
}));

const SUBSCRIPTION = {
  provider: "stripe",
  payments_enabled: true,
  subscription: null,
};

beforeEach(() => {
  vi.resetAllMocks();
  api.getBillingSubscription.mockResolvedValue(SUBSCRIPTION);
});

afterEach(() => {
  onlineManager.setOnline(true);
});

describe("PaymentsSection incomplete data", () => {
  it("shows no plans while the catalog request is paused offline", () => {
    const queryClient = createTestQueryClient();
    queryClient.setQueryData(queryKeys.billing.subscription, SUBSCRIPTION);
    onlineManager.setOnline(false);

    renderWithProviders(<PaymentsSection canManage />, { queryClient });

    expect(screen.getByText("No plans are available yet.")).toBeInTheDocument();
    expect(api.getBillingPlans).not.toHaveBeenCalled();
  });

  it("marks no plan busy when the checked out plan has no key", async () => {
    api.getBillingPlans.mockResolvedValue({
      provider: "stripe",
      payments_enabled: true,
      plans: [
        {
          display_name: "Keyless",
          prices: [{ interval: "month", amount_minor: 100, currency: "usd" }],
          purchasable_intervals: ["month"],
          quota_limits: {},
          stage_limits: null,
        },
      ],
    });
    api.createCheckoutSession.mockReturnValue(new Promise(() => undefined));
    renderWithProviders(<PaymentsSection canManage />);

    await userEvent.click(
      await screen.findByRole("button", { name: "Subscribe" }),
    );

    await waitFor(() =>
      expect(api.createCheckoutSession).toHaveBeenCalledTimes(1),
    );
    expect(screen.getByRole("button", { name: "Subscribe" })).toBeEnabled();
    expect(
      screen.getByRole("button", { name: "Subscribe" }),
    ).not.toHaveAttribute("aria-busy", "true");
  });
});
