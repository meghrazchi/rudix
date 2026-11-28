import { expect, test, type Page, type Route } from "@playwright/test";

// Payments on the Billing tab (0.9.0, R09-03). The API is mocked: no payment provider is
// contacted, and the hosted checkout page is intercepted.

const SESSION_STORAGE_KEY = "rudix.session.v1";
const ORG_ID = "c8ae2f17-c58e-499e-88bf-e6b0a8648c21";
const CHECKOUT_URL = "https://checkout.stripe.com/c/pay/cs_test_e2e";
const PORTAL_URL = "https://billing.stripe.com/p/session/test_e2e";

type Role = "owner" | "admin" | "member";

function session(role: Role) {
  return {
    userId: `e2e-${role}`,
    email: `${role}@example.com`,
    role,
    organizationId: ORG_ID,
    organizationName: "Rudix E2E Org",
    accessToken: "e2e-access-token",
    refreshToken: "e2e-refresh-token",
  };
}

type SubscriptionInfo = {
  plan_key: string;
  plan_name: string;
  status: string;
  interval: "month" | "year" | null;
  current_period_start: string | null;
  current_period_end: string | null;
  cancel_at_period_end: boolean;
  grace_until: string | null;
};

function subscription(overrides: Partial<SubscriptionInfo> = {}) {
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
  } satisfies SubscriptionInfo;
}

const PLANS = {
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

type BillingState = {
  subscription: SubscriptionInfo | null;
  calls: { path: string; idempotencyKey: string | null; body: unknown }[];
};

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "*",
  "access-control-allow-methods": "GET,POST,PUT,PATCH,DELETE,OPTIONS",
};

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    status,
    headers: { "content-type": "application/json", ...CORS },
    body: JSON.stringify(body),
  });
}

function subscriptionBody(state: BillingState) {
  return {
    provider: "stripe",
    payments_enabled: true,
    subscription: state.subscription,
  };
}

async function installMocks(page: Page, state: BillingState): Promise<void> {
  await page.route(CHECKOUT_URL, async (route) => {
    await route.fulfill({
      status: 200,
      headers: { "content-type": "text/html" },
      body: "<html><body><h1>Hosted checkout</h1></body></html>",
    });
  });
  await page.route(PORTAL_URL, async (route) => {
    await route.fulfill({
      status: 200,
      headers: { "content-type": "text/html" },
      body: "<html><body><h1>Hosted billing portal</h1></body></html>",
    });
  });
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^\/api\/v1/, "");
    const method = request.method();
    if (method === "OPTIONS") {
      await route.fulfill({ status: 200, headers: CORS });
      return;
    }
    const record = () =>
      state.calls.push({
        path,
        idempotencyKey: request.headers()["idempotency-key"] ?? null,
        body: request.postData() ? request.postDataJSON() : null,
      });
    if (path === "/notifications/unread-count") {
      await fulfillJson(route, { unread_count: 0 });
    } else if (path === "/billing/subscription" && method === "GET") {
      await fulfillJson(route, subscriptionBody(state));
    } else if (path === "/billing/plans" && method === "GET") {
      await fulfillJson(route, PLANS);
    } else if (path === "/billing/checkout-session") {
      record();
      await fulfillJson(route, {
        session_id: "cs_test_e2e",
        url: CHECKOUT_URL,
      });
    } else if (path === "/billing/subscription/preview-change") {
      record();
      await fulfillJson(route, {
        plan_key: "business",
        interval: "month",
        currency: "usd",
        amount_due_minor: 13427,
        proration_minor: 7500,
        next_billing_at: "2026-02-01T01:00:00Z",
      });
    } else if (path === "/billing/subscription/change") {
      record();
      state.subscription = subscription({
        plan_key: "business",
        plan_name: "Business",
      });
      await fulfillJson(route, subscriptionBody(state));
    } else if (path === "/billing/portal-session") {
      record();
      await fulfillJson(route, { url: PORTAL_URL, expires_at: null });
    } else if (path === "/billing/subscription/cancel") {
      record();
      state.subscription = subscription({ cancel_at_period_end: true });
      await fulfillJson(route, subscriptionBody(state));
    } else {
      await fulfillJson(route, { detail: `No billing mock for ${path}` }, 404);
    }
  });
}

async function openBillingTab(page: Page, role: Role, state: BillingState) {
  await installMocks(page, state);
  await page.addInitScript(
    ({ key, payload }) => {
      window.localStorage.setItem(key, JSON.stringify(payload));
    },
    { key: SESSION_STORAGE_KEY, payload: session(role) },
  );
  await page.goto("/settings?tab=billing");
  const loading = page.getByRole("heading", { name: "Loading session" });
  if (await loading.isVisible().catch(() => false)) {
    await expect(loading).toBeHidden({ timeout: 30_000 });
  }
}

test.describe("Billing payments", () => {
  test("subscribe redirects to the hosted checkout", async ({ page }) => {
    const state: BillingState = { subscription: null, calls: [] };
    await openBillingTab(page, "owner", state);
    const team = page.getByTestId("plan-card-team");
    await expect(team.getByText("$49.00 / month")).toBeVisible();
    await team.getByRole("button", { name: "Subscribe" }).click();
    await expect(page).toHaveURL(CHECKOUT_URL);
    await expect(
      page.getByRole("heading", { name: "Hosted checkout" }),
    ).toBeVisible();
    expect(state.calls).toHaveLength(1);
    expect(state.calls[0].body).toEqual({
      plan_key: "team",
      interval: "month",
    });
    expect(state.calls[0].idempotencyKey).toMatch(/^ui-/);
  });

  test("upgrade shows the proration preview, then changes the plan", async ({
    page,
  }) => {
    const state: BillingState = { subscription: subscription(), calls: [] };
    await openBillingTab(page, "owner", state);
    await expect(
      page.getByTestId("plan-card-team").getByText("Current plan"),
    ).toBeVisible();
    await page
      .getByTestId("plan-card-business")
      .getByRole("button", { name: "Switch to Business" })
      .click();
    const dialog = page.getByTestId("change-plan-dialog");
    await expect(dialog.getByText("$75.00")).toBeVisible();
    await expect(dialog.getByText("$134.27")).toBeVisible();
    await dialog.getByRole("button", { name: "Confirm change" }).click();
    await expect(dialog).toBeHidden();
    await expect(
      page.getByTestId("plan-card-business").getByText("Current plan"),
    ).toBeVisible();
    const change = state.calls.find((c) => c.path.endsWith("/change"));
    expect(change?.idempotencyKey).toMatch(/^ui-/);
  });

  test("cancel at period end shows when the subscription ends", async ({
    page,
  }) => {
    const state: BillingState = { subscription: subscription(), calls: [] };
    await openBillingTab(page, "owner", state);
    await page.getByRole("button", { name: "Cancel subscription" }).click();
    const dialog = page.getByTestId("cancel-subscription-dialog");
    await dialog.getByRole("button", { name: "Cancel at period end" }).click();
    await expect(page.getByTestId("billing-canceling-banner")).toContainText(
      "Your subscription ends on",
    );
    await expect(
      page.getByRole("button", { name: "Resume subscription" }),
    ).toBeVisible();
  });

  test("past-due subscription shows the grace banner", async ({ page }) => {
    const state: BillingState = {
      subscription: subscription({
        status: "past_due",
        grace_until: "2026-01-08T00:00:00Z",
      }),
      calls: [],
    };
    await openBillingTab(page, "owner", state);
    const banner = page.getByTestId("billing-past-due-banner");
    await expect(banner).toContainText("Payment overdue");
    await expect(banner).toContainText("2026");
    await page.getByRole("button", { name: "Manage payment method" }).click();
    await expect(page).toHaveURL(PORTAL_URL);
    await expect(
      page.getByRole("heading", { name: "Hosted billing portal" }),
    ).toBeVisible();
    expect(state.calls.map((c) => c.path)).toEqual(["/billing/portal-session"]);
  });

  test("members without billing:manage see no billing actions", async ({
    page,
  }) => {
    // billing:view and billing:manage belong to owner and billing_admin only; an admin
    // reaches /settings but the Billing tab is restricted, and a member is forbidden.
    const state: BillingState = { subscription: subscription(), calls: [] };
    await openBillingTab(page, "admin", state);
    await expect(
      page.getByRole("heading", { name: "Billing restricted" }),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: /Switch to/ })).toHaveCount(
      0,
    );
    await expect(
      page.getByRole("button", { name: "Cancel subscription" }),
    ).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Subscribe" })).toHaveCount(
      0,
    );
    expect(state.calls).toEqual([]);
  });

  test("a member is forbidden from the Billing tab", async ({ page }) => {
    const state: BillingState = { subscription: subscription(), calls: [] };
    await openBillingTab(page, "member", state);
    await expect(page).toHaveURL(/\/forbidden$/);
    await expect(page.getByTestId("plan-card-team")).toHaveCount(0);
    expect(state.calls).toEqual([]);
  });
});
