import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CancelSubscriptionDialog } from "@/components/settings/billing/CancelSubscriptionDialog";
import { ChangePlanDialog } from "@/components/settings/billing/ChangePlanDialog";
import { PaymentsSection } from "@/components/settings/billing/PaymentsSection";
import { PlanPicker } from "@/components/settings/billing/PlanPicker";
import { SubscriptionStatusBanner } from "@/components/settings/billing/SubscriptionStatusBanner";
import type {
  BillingCatalogPlan,
  BillingSubscriptionInfo,
} from "@/lib/api/billing";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

const mockApi = vi.hoisted(() => ({
  getBillingSubscription: vi.fn(),
  getBillingPlans: vi.fn(),
  createCheckoutSession: vi.fn(),
  resumeSubscription: vi.fn(),
  cancelSubscription: vi.fn(),
  previewPlanChange: vi.fn(),
  changePlan: vi.fn(),
}));

vi.mock("@/lib/api/billing", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/billing")>()),
  getBillingSubscription: () => mockApi.getBillingSubscription(),
  getBillingPlans: () => mockApi.getBillingPlans(),
  createCheckoutSession: (...a: unknown[]) =>
    mockApi.createCheckoutSession(...a),
  resumeSubscription: (...a: unknown[]) => mockApi.resumeSubscription(...a),
  cancelSubscription: (...a: unknown[]) => mockApi.cancelSubscription(...a),
  previewPlanChange: (...a: unknown[]) => mockApi.previewPlanChange(...a),
  changePlan: (...a: unknown[]) => mockApi.changePlan(...a),
}));

const TEAM: BillingCatalogPlan = {
  plan_key: "team",
  display_name: "Team",
  prices: [{ interval: "month", amount_minor: 4900, currency: "usd" }],
  purchasable_intervals: ["month"],
  quota_limits: {},
  stage_limits: null,
};

function subscription(
  overrides: Partial<BillingSubscriptionInfo> = {},
): BillingSubscriptionInfo {
  return {
    plan_key: "team",
    plan_name: "Team",
    status: "active",
    interval: "month",
    current_period_start: "2026-01-01T00:00:00Z",
    current_period_end: "2026-02-01T00:00:00Z",
    cancel_at_period_end: false,
    grace_until: null,
    ...overrides,
  };
}

function render(ui: Parameters<typeof renderWithProviders>[0]) {
  return renderWithProviders(ui, { queryClient: createTestQueryClient() });
}

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, "", "/settings?tab=billing");
  mockApi.getBillingSubscription.mockResolvedValue({
    provider: "stripe",
    payments_enabled: true,
    subscription: null,
  });
  mockApi.getBillingPlans.mockResolvedValue({
    provider: "stripe",
    payments_enabled: true,
    plans: [TEAM],
  });
});

describe("PaymentsSection plan list and actions", () => {
  it("shows that the plans are loading", async () => {
    mockApi.getBillingPlans.mockReturnValue(new Promise(() => {}));
    render(<PaymentsSection canManage />);
    expect(await screen.findByRole("status")).toBeInTheDocument();
  });

  it("shows a plan list failure", async () => {
    mockApi.getBillingPlans.mockRejectedValue(new Error("plans broke"));
    render(<PaymentsSection canManage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("plans broke");
  });

  it("marks the plan being checked out as busy", async () => {
    mockApi.createCheckoutSession.mockReturnValue(new Promise(() => {}));
    render(<PaymentsSection canManage />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Subscribe" }),
    );
    const busy = await screen.findByRole("button", { name: "Subscribe" });
    await waitFor(() => expect(busy).toHaveAttribute("aria-busy", "true"));
    expect(busy).toBeDisabled();
    expect(mockApi.createCheckoutSession).toHaveBeenCalledWith(
      { plan_key: "team", interval: "month" },
      expect.stringMatching(/^ui-/),
    );
  });

  it("reports a failed resume", async () => {
    mockApi.getBillingSubscription.mockResolvedValue({
      provider: "stripe",
      payments_enabled: true,
      subscription: subscription({ cancel_at_period_end: true }),
    });
    mockApi.resumeSubscription.mockRejectedValue(new Error("resume broke"));
    render(<PaymentsSection canManage />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Resume subscription" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("resume broke");
  });
});

describe("PlanPicker", () => {
  function picker(plans: BillingCatalogPlan[], onIntervalChange = vi.fn()) {
    return (
      <PlanPicker
        plans={plans}
        interval="year"
        onIntervalChange={onIntervalChange}
        currentPlanKey={null}
        currentInterval={null}
        hasSubscription={false}
        canManage
        busyPlanKey={null}
        onSelect={vi.fn()}
      />
    );
  }

  it("says when there are no plans", () => {
    render(picker([]));
    expect(screen.getByText("No plans are available yet.")).toBeInTheDocument();
    expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument();
  });

  it("switches the interval and handles a missing price", async () => {
    const onIntervalChange = vi.fn();
    render(picker([TEAM], onIntervalChange));
    expect(screen.getByText("Contact us for pricing")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Subscribe" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Yearly" })).toBeChecked();
    await userEvent.click(screen.getByRole("radio", { name: "Monthly" }));
    expect(onIntervalChange).toHaveBeenCalledWith("month");
  });

  it("formats a yearly price", () => {
    render(
      picker([
        {
          ...TEAM,
          prices: [{ interval: "year", amount_minor: 49000, currency: "usd" }],
        },
      ]),
    );
    expect(screen.getByText("$490.00 / year")).toBeInTheDocument();
  });
});

describe("SubscriptionStatusBanner", () => {
  it("shows an unpaid notice without a grace date", () => {
    render(
      <SubscriptionStatusBanner
        subscription={subscription({ status: "unpaid" })}
        canManage
        onResume={vi.fn()}
        resuming={false}
      />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent(
      "We could not collect your last payment. Update your payment method to keep your plan limits.",
    );
  });

  it("disables resume while it is running", () => {
    render(
      <SubscriptionStatusBanner
        subscription={subscription({ cancel_at_period_end: true })}
        canManage
        onResume={vi.fn()}
        resuming
      />,
    );
    expect(
      screen.getByRole("button", { name: "Resume subscription" }),
    ).toHaveAttribute("aria-busy", "true");
  });

  it("names no date when the end of the period is not known", () => {
    render(
      <SubscriptionStatusBanner
        subscription={subscription({
          cancel_at_period_end: true,
          current_period_end: null,
        })}
        canManage={false}
        onResume={vi.fn()}
        resuming={false}
      />,
    );
    expect(
      screen.getByText("Your subscription ends with this billing period"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("renders nothing for a healthy subscription", () => {
    const { container } = render(
      <SubscriptionStatusBanner
        subscription={subscription()}
        canManage
        onResume={vi.fn()}
        resuming={false}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});

describe("billing dialogs", () => {
  async function confirmChange(onChanged = vi.fn()) {
    mockApi.previewPlanChange.mockResolvedValue({
      plan_key: "team",
      interval: "month",
      currency: "usd",
      amount_due_minor: 1000,
      proration_minor: 500,
      next_billing_at: null,
    });
    render(
      <ChangePlanDialog
        plan={TEAM}
        interval="month"
        onClose={vi.fn()}
        onChanged={onChanged}
      />,
    );
    await screen.findByText("$5.00");
    expect(screen.queryByText(/Next invoice on/)).not.toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: "Confirm change" }),
    );
  }

  it("shows that a plan change is running", async () => {
    mockApi.changePlan.mockReturnValue(new Promise(() => {}));
    await confirmChange();
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Confirm change" }),
      ).toHaveAttribute("aria-busy", "true"),
    );
  });

  it("keeps the dialog with the failure reason and the same key", async () => {
    mockApi.changePlan.mockRejectedValue(new Error("card declined"));
    const onChanged = vi.fn();
    await confirmChange(onChanged);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The plan could not be changed. card declined",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Confirm change" }),
    );
    await waitFor(() => expect(mockApi.changePlan).toHaveBeenCalledTimes(2));
    expect(mockApi.changePlan.mock.calls[1]![1]).toBe(
      mockApi.changePlan.mock.calls[0]![1],
    );
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("reports a failed cancellation", async () => {
    mockApi.cancelSubscription.mockRejectedValue(new Error("try later"));
    const onCanceled = vi.fn();
    render(
      <CancelSubscriptionDialog
        subscription={subscription()}
        onClose={vi.fn()}
        onCanceled={onCanceled}
      />,
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Cancel at period end" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The subscription could not be cancelled. try later",
    );
    expect(onCanceled).not.toHaveBeenCalled();
  });
});
