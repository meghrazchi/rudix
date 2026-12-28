import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { BillingPage } from "@/components/admin/console/BillingPage";
import type { AppRole } from "@/lib/auth-session";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));

const ENDPOINTS = {
  PLAN: "/billing/plan",
  USAGE: "/billing/usage",
  QUOTAS: "/billing/quotas",
  INVOICES: "/billing/invoices",
  CONTACT: "/billing/contact",
} as const;

const plan = (over: Record<string, unknown> = {}) => ({
  plan_name: "Team",
  status: "active",
  billing_cycle: "monthly",
  renewal_date: "2027-01-01T12:00:00Z",
  trial_end_date: null,
  seats_used: 42,
  seats_included: 50,
  storage_used_gb: 128,
  storage_included_gb: 200,
  monthly_questions_used: 4210,
  monthly_questions_included: 5000,
  can_manage_subscription: true,
  can_cancel_plan: true,
  ...over,
});
const usage = (over: Record<string, unknown> = {}) => ({
  range: { from: "2026-11-26", to: "2026-12-26" },
  documents_uploaded: 310,
  indexed_documents: 302,
  storage_used_gb: 12,
  total_chunks: 48210,
  questions_asked: 4321,
  avg_confidence: 0.81,
  avg_latency_ms: 2340,
  input_tokens: 7_100_000,
  output_tokens: 1_100_000,
  estimated_llm_cost_usd: 109.4,
  evaluation_runs: 14,
  agent_runs: 86,
  connector_sync_jobs: 212,
  failed_indexing_jobs: 3,
  ...over,
});
const quota = (resource: string, used: number, limit: number | null) => ({
  resource,
  label: resource,
  used,
  limit,
  unit: "",
});
const invoice = (over: Record<string, unknown> = {}) => ({
  id: "INV-12",
  date: "2026-12-01T12:00:00Z",
  amount_usd: 49,
  status: "paid",
  download_url: "https://pay.example.com/12",
  ...over,
});
const contact = (over: Record<string, unknown> = {}) => ({
  email: "accounts@example.com",
  name: "Example Ltd",
  address_line1: "Main street 4",
  address_line2: null,
  city: "Berlin",
  state: null,
  postal_code: "10115",
  country: "DE",
  tax_id: null,
  payment_method_summary: null,
  ...over,
});
const payments = (enabled: boolean) => ({
  provider: enabled ? "stripe" : "none",
  payments_enabled: enabled,
  subscription: null,
});

function configure(names: (keyof typeof ENDPOINTS)[]) {
  for (const name of names) {
    vi.stubEnv(`NEXT_PUBLIC_BILLING_${name}_URL`, ENDPOINTS[name]);
  }
}
const open = (role: AppRole = "owner") =>
  renderWithProviders(<BillingPage />, { session: testSession(role) });
const section = async (name: string) =>
  (await screen.findByRole("heading", { name })).closest("section")!;

beforeEach(() => {
  api.current = createFakeApi();
  api.current.reply({
    "/billing/subscription": payments(true),
    "/billing/plans": { ...payments(true), plans: [] },
    [ENDPOINTS.PLAN]: plan(),
    [ENDPOINTS.USAGE]: usage(),
    [ENDPOINTS.QUOTAS]: [quota("seats", 42, 50)],
    [ENDPOINTS.INVOICES]: [invoice()],
    [ENDPOINTS.CONTACT]: contact(),
  });
  configure(["PLAN", "USAGE", "QUOTAS", "INVOICES", "CONTACT"]);
});
afterEach(() => vi.unstubAllEnvs());

describe("who can open billing", () => {
  it.each(["member", "viewer"] as const)("refuses a %s", (role) => {
    open(role);
    expect(
      screen.getByText("Billing is for owners and billing admins"),
    ).toBeInTheDocument();
    expect(api.current.calls).toEqual([]);
  });

  it("opens for a billing admin", async () => {
    open("billing_admin");
    expect(
      screen.getByRole("heading", { level: 1, name: "Billing" }),
    ).toBeInTheDocument();
    expect(await screen.findByText("Team")).toBeInTheDocument();
  });
});

describe("without billing addresses", () => {
  beforeEach(() => {
    vi.unstubAllEnvs();
  });

  it("says that the installation shows no details", async () => {
    open();
    expect(
      screen.getByText("This installation does not show billing details here."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Open billing portal" }),
    ).not.toBeInTheDocument();
    await waitFor(() =>
      expect(
        api.current.calls.every((call) =>
          ["/billing/subscription", "/billing/plans"].includes(call.path),
        ),
      ).toBe(true),
    );
  });

  it("links to the billing portal in a new tab", () => {
    vi.stubEnv("NEXT_PUBLIC_SETTINGS_BILLING_URL", "https://pay.example.com");
    open();
    const link = screen.getByRole("link", { name: "Open billing portal" });
    expect(link).toHaveAttribute("href", "https://pay.example.com");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(
      screen.getByText("Plan, usage and invoices are in the billing portal."),
    ).toBeInTheDocument();
  });

  it("shows the limits of the plan when there is no list of limits", async () => {
    vi.stubEnv("NEXT_PUBLIC_FEATURE_UNAVAILABLE_BACKEND_ENDPOINTS", "true");
    configure(["PLAN"]);
    api.current.reply({
      [ENDPOINTS.PLAN]: plan({
        monthly_questions_used: null,
        monthly_questions_included: null,
      }),
    });
    open();
    const limits = await section("Limits");
    expect(within(limits).getByText("42 of 50")).toBeInTheDocument();
    expect(within(limits).getByText("128 GB of 200 GB")).toBeInTheDocument();
    expect(within(limits).getByText("0, no limit")).toBeInTheDocument();
  });
});

describe("plan", () => {
  it("names the plan, its cycle and the renewal date", async () => {
    open();
    const part = await section("Your plan");
    expect(await within(part).findByText("Team")).toBeInTheDocument();
    expect(
      within(part).getByText("Active and paid up to date."),
    ).toBeInTheDocument();
    expect(within(part).getByText("Monthly")).toBeInTheDocument();
    expect(within(part).getByText("Renews on")).toBeInTheDocument();
    expect(within(part).getByText(/2027/)).toBeInTheDocument();
  });

  it("shows the end of a trial instead of a renewal", async () => {
    api.current.reply({
      [ENDPOINTS.PLAN]: plan({
        status: "trialing",
        trial_end_date: "2026-12-30T12:00:00Z",
      }),
    });
    open();
    expect(await screen.findByText("Trial ends")).toBeInTheDocument();
    expect(screen.getByText("You are trying this plan.")).toBeInTheDocument();
    expect(screen.queryByText("Renews on")).not.toBeInTheDocument();
  });

  it.each([
    ["past_due", "A payment is missing. Check the payment method."],
    ["cancelled", "This subscription has ended."],
    ["free", "Free of charge."],
    ["self_hosted", "Run by your organization, without billing in Rudix."],
  ])("explains the state %s without dates", async (status, text) => {
    api.current.reply({
      [ENDPOINTS.PLAN]: plan({
        status,
        billing_cycle: null,
        renewal_date: null,
      }),
    });
    open();
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.queryByText("Billed")).not.toBeInTheDocument();
  });

  it("does not show invented data without a payment provider", async () => {
    api.current.reply({ "/billing/subscription": payments(false) });
    open();
    expect(
      await screen.findByText("No payment provider connected"),
    ).toBeInTheDocument();
    expect(screen.queryByText("Team")).not.toBeInTheDocument();
    expect(screen.queryByText("Renews on")).not.toBeInTheDocument();
    const costs = await section("Estimated cost per month");
    expect(await within(costs).findByText("December 2026")).toBeInTheDocument();
    expect(within(costs).getByText("$49.00")).toBeInTheDocument();
    expect(within(costs).queryByText("Paid")).not.toBeInTheDocument();
    expect(
      screen.getByText("Worked out from usage. These are not invoices."),
    ).toBeInTheDocument();
    expect(
      screen.queryByText(/changed at the payment provider/),
    ).not.toBeInTheDocument();
  });
});

describe("limits", () => {
  it("shows how much is used and warns from 80 percent", async () => {
    api.current.reply({
      [ENDPOINTS.QUOTAS]: [
        quota("uploads", 79, 100),
        quota("seats", 80, 100),
        quota("questions", 5000, 5000),
        quota("tokens", 0, 0),
        quota("connectors", 3, null),
      ],
    });
    open();
    const part = await section("Limits");
    const uploads = await within(part).findByRole("progressbar", {
      name: "Uploads",
    });
    expect(uploads).toHaveAttribute("aria-valuenow", "79");
    expect(within(part).getByText("79%")).not.toHaveClass("text-app-warning");
    expect(within(part).getByText("80%")).toHaveClass("text-app-warning");
    expect(within(part).getAllByText("Reached")).toHaveLength(2);
    expect(within(part).getByText("3, no limit")).toBeInTheDocument();
    expect(within(part).getAllByRole("progressbar")).toHaveLength(4);
  });

  it("says when there are none", async () => {
    api.current.reply({ [ENDPOINTS.QUOTAS]: [] });
    open();
    expect(await screen.findByText("No limits are set")).toBeInTheDocument();
  });
});

describe("usage", () => {
  it("sends those who have the usage page there", async () => {
    open("owner");
    const part = await section("Usage");
    expect(
      within(part).getByRole("link", { name: "Usage and cost" }),
    ).toHaveAttribute("href", "/admin/insights/usage");
    expect(api.current.callsTo(ENDPOINTS.USAGE)).toHaveLength(0);
  });

  it("shows the figures and loads another period", async () => {
    open("billing_admin");
    const part = await section("Usage");
    expect(await within(part).findByText("$109.40")).toBeInTheDocument();
    expect(within(part).getByText("4,321")).toBeInTheDocument();
    expect(within(part).getByText("12 GB")).toBeInTheDocument();
    expect(within(part).getByText("7.1M")).toBeInTheDocument();
    expect(within(part).getByText("81%")).toBeInTheDocument();
    fireEvent.change(within(part).getByLabelText("Period"), {
      target: { value: "7d" },
    });
    await waitFor(() =>
      expect(api.current.callsTo(ENDPOINTS.USAGE)).toHaveLength(2),
    );
  });

  it("says when no cost was recorded", async () => {
    api.current.reply({
      [ENDPOINTS.USAGE]: usage({
        estimated_llm_cost_usd: null,
        avg_latency_ms: null,
      }),
    });
    open("billing_admin");
    expect(await screen.findByText("No cost was recorded")).toBeInTheDocument();
  });
});

describe("invoices", () => {
  it("lists them and only links to safe addresses", async () => {
    api.current.reply({
      [ENDPOINTS.INVOICES]: [
        invoice(),
        invoice({
          id: "INV-11",
          status: "open",
          download_url: "http://unsafe.example.com/11",
        }),
        invoice({ id: "INV-10", status: "void", download_url: null }),
      ],
    });
    open();
    const part = await section("Invoices");
    expect(
      await within(part).findByRole("link", {
        name: "Download invoice INV-12",
      }),
    ).toHaveAttribute("href", "https://pay.example.com/12");
    expect(within(part).getAllByRole("link")).toHaveLength(1);
    expect(within(part).getByText("Paid")).toBeInTheDocument();
    expect(within(part).getByText("Open")).toBeInTheDocument();
    expect(within(part).getByText("Void")).toBeInTheDocument();
  });

  it("says when there are none", async () => {
    api.current.reply({ [ENDPOINTS.INVOICES]: [] });
    open();
    expect(await screen.findByText("Nothing here yet")).toBeInTheDocument();
  });
});

describe("billing contact", () => {
  it("shows name, address and where to change them, never card details", async () => {
    api.current.reply({
      [ENDPOINTS.CONTACT]: contact({
        payment_method_summary: "Visa 4242 4242 4242 4242",
      }),
    });
    const { container } = open();
    const part = await section("Billing contact");
    expect(
      await within(part).findByText("Main street 4, 10115 Berlin, DE"),
    ).toBeInTheDocument();
    expect(
      within(part).getByText(/changed at the payment provider/),
    ).toBeInTheDocument();
    expect(container.textContent).not.toContain("4242");
  });
});

describe("errors", () => {
  it("lets each part be loaded again on its own", async () => {
    const paths = Object.values(ENDPOINTS);
    api.current.reply(
      Object.fromEntries(
        [...paths, "/billing/plans"].map((path) => [path, apiFailure(503)]),
      ),
    );
    open("billing_admin");
    for (const [name, path] of [
      ["Plans", "/billing/plans"],
      ["Your plan", ENDPOINTS.PLAN],
      ["Limits", ENDPOINTS.QUOTAS],
      ["Usage", ENDPOINTS.USAGE],
      ["Invoices", ENDPOINTS.INVOICES],
      ["Billing contact", ENDPOINTS.CONTACT],
    ] as const) {
      const part = await section(name);
      const [retry] = await within(part).findAllByRole("button", {
        name: /^(Retry|Try again)$/,
      });
      fireEvent.click(retry!);
      await waitFor(() => expect(api.current.callsTo(path)).toHaveLength(2));
    }
  });
});
