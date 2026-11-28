import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  afterAll,
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";

import { PaymentsSection } from "@/components/settings/billing/PaymentsSection";
import type {
  BillingPlansResponse,
  BillingSubscriptionInfo,
  BillingSubscriptionResponse,
} from "@/lib/api/billing";
import { renderWithProviders } from "@/test/render";

const redirect = vi.hoisted(() => ({ calls: [] as string[] }));

vi.mock("@/components/settings/billing/redirect", async (importOriginal) => ({
  ...(await importOriginal<
    typeof import("@/components/settings/billing/redirect")
  >()),
  redirectToProvider: (url: string) => {
    redirect.calls.push(url);
  },
}));

const API = "http://api.test";

const PLANS: BillingPlansResponse = {
  provider: "stripe",
  payments_enabled: true,
  plans: [
    {
      plan_key: "team",
      display_name: "Team",
      prices: [{ interval: "month", amount_minor: 4900, currency: "usd" }],
      purchasable_intervals: ["month"],
      quota_limits: {},
      stage_limits: null,
    },
    {
      plan_key: "business",
      display_name: "Business",
      prices: [{ interval: "month", amount_minor: 19900, currency: "usd" }],
      purchasable_intervals: ["month"],
      quota_limits: {},
      stage_limits: null,
    },
  ],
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

function subscriptionResponse(
  info: BillingSubscriptionInfo | null,
  enabled = true,
): BillingSubscriptionResponse {
  return {
    provider: enabled ? "stripe" : "none",
    payments_enabled: enabled,
    subscription: info,
  };
}

type Recorded = { path: string; key: string | null; body: unknown };
let recorded: Recorded[] = [];
let current: BillingSubscriptionResponse = subscriptionResponse(null);

async function record(request: Request, path: string): Promise<void> {
  const text = await request.text();
  recorded.push({
    path,
    key: request.headers.get("Idempotency-Key"),
    body: text ? JSON.parse(text) : null,
  });
}

const server = setupServer(
  http.get(`${API}/billing/subscription`, () => HttpResponse.json(current)),
  http.get(`${API}/billing/plans`, () => HttpResponse.json(PLANS)),
  http.post(`${API}/billing/checkout-session`, async ({ request }) => {
    await record(request, "checkout");
    return HttpResponse.json({
      session_id: "cs_test_1",
      url: "https://checkout.stripe.com/c/pay/cs_test_1",
    });
  }),
  http.post(
    `${API}/billing/subscription/preview-change`,
    async ({ request }) => {
      await record(request, "preview");
      return HttpResponse.json({
        plan_key: "business",
        interval: "month",
        currency: "usd",
        amount_due_minor: 13427,
        proration_minor: 7500,
        next_billing_at: "2026-02-01T01:00:00Z",
      });
    },
  ),
  http.post(`${API}/billing/subscription/change`, async ({ request }) => {
    await record(request, "change");
    current = subscriptionResponse(
      subscription({ plan_key: "business", plan_name: "Business" }),
    );
    return HttpResponse.json(current);
  }),
  http.post(`${API}/billing/subscription/cancel`, async ({ request }) => {
    await record(request, "cancel");
    current = subscriptionResponse(
      subscription({ cancel_at_period_end: true }),
    );
    return HttpResponse.json(current);
  }),
  http.post(`${API}/billing/portal-session`, async ({ request }) => {
    await record(request, "portal");
    return HttpResponse.json({
      url: "https://billing.stripe.com/p/session/test_1",
      expires_at: null,
    });
  }),
  http.post(`${API}/billing/subscription/resume`, async ({ request }) => {
    await record(request, "resume");
    current = subscriptionResponse(subscription());
    return HttpResponse.json(current);
  }),
);

const SESSION = {
  userId: "owner-1",
  email: "owner@example.com",
  role: "owner" as const,
  organizationId: "org-1",
  organizationName: "Org One",
  accessToken: "token-1",
};

function renderSection(canManage = true) {
  return renderWithProviders(<PaymentsSection canManage={canManage} />, {
    session: SESSION,
  });
}

describe("PaymentsSection", () => {
  beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
  afterEach(() => server.resetHandlers());
  afterAll(() => server.close());
  beforeEach(() => {
    process.env.NEXT_PUBLIC_API_URL = API;
    recorded = [];
    redirect.calls = [];
    current = subscriptionResponse(null);
    window.history.replaceState(null, "", "/settings?tab=billing");
  });

  it("renders nothing while payments are off", async () => {
    current = subscriptionResponse(null, false);
    const { container } = renderSection();
    await waitFor(() => expect(recorded).toEqual([]));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(container).toBeEmptyDOMElement();
  });

  it("subscribes through hosted checkout with an idempotency key", async () => {
    renderSection();
    const team = await screen.findByTestId("plan-card-team");
    expect(within(team).getByText("$49.00 / month")).toBeInTheDocument();
    await userEvent.click(
      within(team).getByRole("button", { name: "Subscribe" }),
    );
    await waitFor(() =>
      expect(redirect.calls).toEqual([
        "https://checkout.stripe.com/c/pay/cs_test_1",
      ]),
    );
    expect(recorded).toHaveLength(1);
    expect(recorded[0].body).toEqual({ plan_key: "team", interval: "month" });
    expect(recorded[0].key).toMatch(/^ui-[A-Za-z0-9-]{8,}$/);
  });

  it("refuses a checkout URL that is not https", async () => {
    server.use(
      http.post(`${API}/billing/checkout-session`, () =>
        HttpResponse.json({ session_id: "cs", url: "http://evil.example/pay" }),
      ),
    );
    renderSection();
    const team = await screen.findByTestId("plan-card-team");
    await userEvent.click(
      within(team).getByRole("button", { name: "Subscribe" }),
    );
    expect(
      await screen.findByText(/checkout link was not secure/),
    ).toBeInTheDocument();
    expect(redirect.calls).toEqual([]);
  });

  it("shows a checkout error from the API", async () => {
    server.use(
      http.post(`${API}/billing/checkout-session`, () =>
        HttpResponse.json(
          {
            detail: {
              code: "subscription_exists",
              message: "Already subscribed",
            },
          },
          { status: 409 },
        ),
      ),
    );
    renderSection();
    const team = await screen.findByTestId("plan-card-team");
    await userEvent.click(
      within(team).getByRole("button", { name: "Subscribe" }),
    );
    expect(
      await screen.findByText(/Checkout could not be started/),
    ).toBeInTheDocument();
  });

  it("previews the proration and changes the plan", async () => {
    current = subscriptionResponse(subscription());
    renderSection();
    const business = await screen.findByTestId("plan-card-business");
    expect(
      within(await screen.findByTestId("plan-card-team")).getByText(
        "Current plan",
      ),
    ).toBeInTheDocument();
    await userEvent.click(
      within(business).getByRole("button", { name: "Switch to Business" }),
    );
    const dialog = await screen.findByTestId("change-plan-dialog");
    expect(await within(dialog).findByText("$75.00")).toBeInTheDocument();
    expect(within(dialog).getByText("$134.27")).toBeInTheDocument();
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Confirm change" }),
    );
    await waitFor(() =>
      expect(screen.queryByTestId("change-plan-dialog")).toBeNull(),
    );
    const change = recorded.find((r) => r.path === "change");
    expect(change?.body).toEqual({ plan_key: "business", interval: "month" });
    expect(change?.key).toMatch(/^ui-/);
    expect(
      within(await screen.findByTestId("plan-card-business")).getByText(
        "Current plan",
      ),
    ).toBeInTheDocument();
  });

  it("shows a preview error and closes the dialog", async () => {
    current = subscriptionResponse(subscription());
    server.use(
      http.post(`${API}/billing/subscription/preview-change`, () =>
        HttpResponse.json({ detail: "x" }, { status: 502 }),
      ),
    );
    renderSection();
    const business = await screen.findByTestId("plan-card-business");
    await userEvent.click(within(business).getByRole("button"));
    const dialog = await screen.findByTestId("change-plan-dialog");
    expect(
      await within(dialog).findByText(/could not be calculated/),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByRole("button", { name: "Confirm change" }),
    ).toBeDisabled();
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Close" }),
    );
    expect(screen.queryByTestId("change-plan-dialog")).toBeNull();
  });

  it("cancels at period end and resumes", async () => {
    current = subscriptionResponse(subscription());
    renderSection();
    await userEvent.click(
      await screen.findByRole("button", { name: "Cancel subscription" }),
    );
    const dialog = await screen.findByTestId("cancel-subscription-dialog");
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Cancel at period end" }),
    );
    const banner = await screen.findByTestId("billing-canceling-banner");
    expect(banner).toHaveTextContent("Your subscription ends on");
    expect(recorded.find((r) => r.path === "cancel")?.body).toEqual({
      at_period_end: true,
    });
    await userEvent.click(
      within(banner).getByRole("button", { name: "Resume subscription" }),
    );
    await waitFor(() =>
      expect(screen.queryByTestId("billing-canceling-banner")).toBeNull(),
    );
    expect(recorded.map((r) => r.path)).toEqual(["cancel", "resume"]);
  });

  it("keeps the subscription when the cancel dialog is dismissed", async () => {
    current = subscriptionResponse(subscription({ current_period_end: null }));
    renderSection();
    await userEvent.click(
      await screen.findByRole("button", { name: "Cancel subscription" }),
    );
    const dialog = await screen.findByTestId("cancel-subscription-dialog");
    expect(dialog).toHaveTextContent("until the end of the billing period");
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Keep subscription" }),
    );
    expect(screen.queryByTestId("cancel-subscription-dialog")).toBeNull();
    expect(recorded).toEqual([]);
  });

  it("shows the past-due banner with the grace end", async () => {
    current = subscriptionResponse(
      subscription({ status: "past_due", grace_until: "2026-01-08T00:00:00Z" }),
    );
    renderSection();
    const banner = await screen.findByTestId("billing-past-due-banner");
    expect(banner).toHaveTextContent("Payment overdue");
    expect(banner).toHaveTextContent("2026");
  });

  it("shows no actions without billing:manage", async () => {
    current = subscriptionResponse(
      subscription({ cancel_at_period_end: true }),
    );
    renderSection(false);
    expect(await screen.findByTestId("plan-card-business")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Switch to/ })).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Cancel subscription" }),
    ).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Resume subscription" }),
    ).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Manage payment method" }),
    ).toBeNull();
    expect(
      screen.getByText(/Only owners and billing admins/),
    ).toBeInTheDocument();
  });

  it("polls after a successful checkout until the subscription is live", async () => {
    window.history.replaceState(
      null,
      "",
      "/settings?tab=billing&checkout=success",
    );
    let calls = 0;
    server.use(
      http.get(`${API}/billing/subscription`, () => {
        calls += 1;
        return HttpResponse.json(
          calls < 2
            ? subscriptionResponse(null)
            : subscriptionResponse(subscription()),
        );
      }),
    );
    renderSection();
    expect(
      await screen.findByText("Confirming your subscription…"),
    ).toBeInTheDocument();
    expect(
      await screen.findByText("Your subscription is active.", undefined, {
        timeout: 5000,
      }),
    ).toBeInTheDocument();
    expect(calls).toBeGreaterThanOrEqual(2);
  });

  it("stops polling after the time limit", async () => {
    window.history.replaceState(
      null,
      "",
      "/settings?tab=billing&checkout=success",
    );
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      renderSection();
      expect(
        await screen.findByText("Confirming your subscription…"),
      ).toBeInTheDocument();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });
      expect(
        await screen.findByText(/Your payment is being processed/),
      ).toBeInTheDocument();
      expect(screen.queryByText("Confirming your subscription…")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("tells the user when checkout was cancelled", async () => {
    window.history.replaceState(
      null,
      "",
      "/settings?tab=billing&checkout=cancel",
    );
    renderSection();
    expect(
      await screen.findByText("Checkout was cancelled. Nothing was changed."),
    ).toBeInTheDocument();
  });
  it("opens the hosted billing portal to update the payment method", async () => {
    current = subscriptionResponse(
      subscription({ status: "past_due", grace_until: "2026-01-08T00:00:00Z" }),
    );
    renderSection();
    await userEvent.click(
      await screen.findByRole("button", { name: "Manage payment method" }),
    );
    await waitFor(() =>
      expect(redirect.calls).toEqual([
        "https://billing.stripe.com/p/session/test_1",
      ]),
    );
    expect(recorded.map((r) => r.path)).toEqual(["portal"]);
  });

  it("refuses a portal URL that is not https", async () => {
    current = subscriptionResponse(subscription());
    server.use(
      http.post(`${API}/billing/portal-session`, () =>
        HttpResponse.json({
          url: "http://evil.example/portal",
          expires_at: null,
        }),
      ),
    );
    renderSection();
    await userEvent.click(
      await screen.findByRole("button", { name: "Manage payment method" }),
    );
    expect(
      await screen.findByText(/billing portal link was not secure/),
    ).toBeInTheDocument();
    expect(redirect.calls).toEqual([]);
  });

  it("shows a portal error from the API", async () => {
    current = subscriptionResponse(subscription());
    server.use(
      http.post(`${API}/billing/portal-session`, () =>
        HttpResponse.json(
          {
            detail: {
              code: "provider_unavailable",
              message: "The payment provider could not be reached",
            },
          },
          { status: 502 },
        ),
      ),
    );
    renderSection();
    await userEvent.click(
      await screen.findByRole("button", { name: "Manage payment method" }),
    );
    expect(
      await screen.findByText(/billing portal could not be opened/),
    ).toBeInTheDocument();
    expect(redirect.calls).toEqual([]);
  });
});
