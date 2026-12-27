import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminOverviewPage } from "@/components/admin/console/AdminOverviewPage";
import type { AppRole } from "@/lib/auth-session";
import { apiFailure, createFakeApi, type FakeCall } from "@/test/fake-api";
import {
  buildNextNavigationMock,
  createMockNavigationState,
} from "@/test/navigation";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  current: null as unknown as ReturnType<typeof createFakeApi>,
}));
const nav = vi.hoisted(() => ({
  state: null as unknown as ReturnType<typeof createMockNavigationState>,
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: [string]) => api.current.request(...args),
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/admin",
  useSearchParams: () => buildNextNavigationMock(nav.state).useSearchParams(),
  useRouter: () => buildNextNavigationMock(nav.state).useRouter(),
}));
vi.mock("@/components/ui/charts/ChartPlot", () => ({ default: () => null }));

const isoDay = (daysAgo: number) =>
  new Date(Date.now() - daysAgo * 86_400_000).toISOString().slice(0, 10);

const usage = (call: FakeCall) => {
  const isCurrent = call.query.to === isoDay(0);
  return {
    series: [
      {
        period_start: call.query.to,
        active_users: 4,
        estimated_cost_usd: 6,
      },
    ],
    totals: {
      active_users: isCurrent ? 12 : 10,
      estimated_cost_usd: isCurrent ? 6 : 8,
      documents: 40,
      indexed_documents: 36,
    },
    top_models: [
      { model_name: "model-a", estimated_cost_usd: 6 },
      { model_name: "model-b", estimated_cost_usd: 2 },
    ],
  };
};

const connection = (status: string, error: string | null = null) => ({
  id: status,
  status,
  error_message: error,
});

function replyWithData() {
  api.current.reply({
    "/admin/query-analytics/trends": {
      points: [
        { date: isoDay(1), total_queries: 30 },
        { date: isoDay(40), total_queries: 20 },
      ],
    },
    "/admin/usage/dashboard": usage,
    "/admin/trust-analytics": {
      daily_trends: [
        {
          date: isoDay(1),
          answer_count: 10,
          not_found_count: 1,
          high_trust_count: 7,
        },
        {
          date: isoDay(40),
          answer_count: 10,
          not_found_count: 3,
          high_trust_count: 7,
        },
      ],
    },
    "/admin/status": {
      active_incidents: [{ id: "i" }],
      open_failed_job_count: 3,
    },
    "/admin/quotas/usage": {
      quota_usage: [
        { near_limit: true, over_soft_limit: true, over_hard_limit: false },
        { near_limit: true, over_soft_limit: false, over_hard_limit: false },
        { near_limit: false, over_soft_limit: false, over_hard_limit: false },
      ],
    },
    "/connectors/connections": {
      items: [
        connection("active"),
        connection("active", "x"),
        connection("error"),
      ],
    },
    "/agent/approvals": { approvals: [], total: 2 },
    "/admin/permissions/conflicts": { items: [], total: 1 },
    "/feedback-review": { items: [], total: 7 },
    "/admin/query-analytics/gaps": {
      total: 12,
      items: [{ gap_id: "g", topic_label: "VPN abroad", occurrence_count: 4 }],
    },
  });
}

function replyEmpty() {
  api.current.reply({
    "/admin/query-analytics/trends": { points: [] },
    "/admin/usage/dashboard": {
      series: [],
      totals: { active_users: 0, estimated_cost_usd: 0, documents: 0 },
      top_models: [],
    },
    "/admin/trust-analytics": { daily_trends: [] },
    "/admin/status": { active_incidents: [], open_failed_job_count: 0 },
    "/admin/quotas/usage": { quota_usage: [] },
    "/connectors/connections": { items: [] },
    "/admin/permissions/conflicts": { items: [], total: 0 },
    "/feedback-review": { items: [], total: 0 },
    "/admin/query-analytics/gaps": { total: 0, items: [] },
  });
}

const render = (role: AppRole = "owner") =>
  renderWithProviders(<AdminOverviewPage />, {
    session: {
      userId: "u",
      email: "dana@example.com",
      role,
      organizationId: "org",
      organizationName: "Org",
      accessToken: "token",
    },
  });
const attention = () => screen.getByRole("region", { name: "Needs attention" });

beforeEach(() => {
  vi.unstubAllEnvs();
  api.current = createFakeApi();
  nav.state = createMockNavigationState();
});

describe("admin overview for owners and admins", () => {
  it("lists what needs attention first, most urgent on top, with links", async () => {
    replyWithData();
    render();
    await within(attention()).findByText("7 new feedback entries");
    await within(attention()).findByText("2 approvals are waiting");
    const links = within(attention()).getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/admin/system/incidents",
      "/admin/organization/limits",
      "/admin/sources/processing?tab=failed",
      "/admin/organization/limits",
      "/admin/sources/connectors",
      "/workspace/agent",
      "/admin/people/roles?tab=access",
      "/admin/insights/feedback",
    ]);
    expect(links[1]).toHaveTextContent("1 limit exceeded");
    expect(links[3]).toHaveTextContent("1 limit is almost reached");
    expect(links[4]).toHaveTextContent("2 sources have a problem");
  });

  it("shows four figures with their change and a link to the page behind", async () => {
    replyWithData();
    render();
    const questions = await screen.findByRole("link", {
      name: /^Questions asked 30/,
    });
    expect(questions).toHaveTextContent("+50%");
    expect(questions).toHaveAttribute(
      "href",
      "/admin/insights/quality?tab=gaps&period=30d",
    );
    const people = await screen.findByRole("link", {
      name: /^Active people 12/,
    });
    await waitFor(() => expect(people).toHaveTextContent("+20%"));
    const answered = await screen.findByRole("link", {
      name: /^Questions answered 90%/,
    });
    expect(answered).toHaveTextContent("+20 points");
    // Lower cost is shown without judging it.
    const cost = screen.getByRole("link", { name: /^Estimated cost \$6.00/ });
    expect(cost).toHaveTextContent("-25%");
    expect(cost).toHaveAttribute("href", "/admin/insights/usage?period=30d");
  });

  it("shows four charts that say their point", async () => {
    replyWithData();
    render();
    for (const [title, summary] of [
      ["Questions over time", /30 questions/],
      ["Active people over time", /4 people/],
      ["Cost over time", "model-a causes 75% of the model cost."],
      ["Answer quality", "90% answered, 70% with high trust."],
    ] as const) {
      const chart = screen.getByRole("region", { name: title });
      expect(await within(chart).findByText(summary)).toBeInTheDocument();
    }
  });

  it("asks four times per period and lets one selector change all of it", async () => {
    replyWithData();
    render();
    await screen.findByText("VPN abroad");
    const paths = [
      "/admin/query-analytics/trends",
      "/admin/usage/dashboard",
      "/admin/trust-analytics",
    ];
    expect(paths.map((path) => api.current.callsTo(path).length)).toEqual([
      1, 2, 1,
    ]);
    await userEvent.selectOptions(screen.getByLabelText("Period"), "90d");
    expect(nav.state.replace).toHaveBeenCalledWith("/admin?period=90d", {
      scroll: false,
    });
  });

  it("draws 90 days by week and compares no answers beyond the limit", async () => {
    nav.state = createMockNavigationState({
      searchParams: new URLSearchParams("period=90d"),
    });
    replyWithData();
    render();
    const answered = await screen.findByRole("link", {
      name: /^Questions answered/,
    });
    await waitFor(() => expect(answered).toHaveTextContent("80%"));
    expect(answered).not.toHaveTextContent("points");
    expect(api.current.callsTo("/admin/trust-analytics")[0].query).toEqual({
      from: isoDay(89),
      to: isoDay(0),
    });
    expect(
      api.current.callsTo("/admin/usage/dashboard")[0].query.granularity,
    ).toBe("week");
    expect(await screen.findAllByText(/Most in the week of/)).toHaveLength(2);
  });

  it("tells a new organization how to start, without empty charts", async () => {
    replyEmpty();
    render();
    expect(
      await screen.findByText("Nothing needs your attention right now."),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getAllByText("No data yet")).toHaveLength(4),
    );
    expect(
      screen.getAllByText("Appears after the first question in chat."),
    ).toHaveLength(2);
    expect(screen.queryByRole("region", { name: "Cost over time" })).toBeNull();
    expect(
      await screen.findByText("No open topics right now."),
    ).toBeInTheDocument();
  });

  it("says that the quality of answers was not recorded, not that nobody asked", async () => {
    replyWithData();
    api.current.reply({ "/admin/trust-analytics": { daily_trends: [] } });
    render();
    expect(
      await screen.findByText(
        "The server has not recorded how these questions were answered.",
      ),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(
        screen.queryByRole("region", { name: "Answer quality" }),
      ).toBeNull(),
    );
  });

  it("keeps the page when requests fail and retries only those", async () => {
    replyWithData();
    api.current.reply({
      "/admin/usage/dashboard": apiFailure(503),
      "/admin/query-analytics/trends": apiFailure(503),
      "/admin/trust-analytics": apiFailure(503),
      "/admin/query-analytics/gaps": apiFailure(503),
      "/admin/status": apiFailure(503),
    });
    render();
    const retryAttention = await within(attention()).findByRole("button", {
      name: "Try again",
    });
    expect(
      within(attention()).getByText("One check could not be loaded."),
    ).toBeInTheDocument();
    expect(
      within(attention()).getByText("7 new feedback entries"),
    ).toBeInTheDocument();
    expect(await screen.findAllByText("Could not be loaded")).toHaveLength(4);

    replyWithData();
    await userEvent.click(retryAttention);
    expect(
      await within(attention()).findByText("3 failed jobs"),
    ).toBeInTheDocument();
    for (const name of [
      "Questions over time",
      "Active people over time",
      "Answer quality",
    ]) {
      const chart = screen.getByRole("region", { name });
      await userEvent.click(
        within(chart).getByRole("button", { name: "Retry" }),
      );
    }
    await userEvent.click(
      within(
        screen.getByRole("region", { name: "Questions without a good answer" }),
      ).getByRole("button", { name: "Retry" }),
    );
    expect(await screen.findByText("VPN abroad")).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByText("Could not be loaded")).toBeNull(),
    );
  });

  it("retries a figure on its own and the cost chart too", async () => {
    replyWithData();
    api.current.reply({ "/admin/usage/dashboard": apiFailure(503) });
    render();
    const tiles = await screen.findAllByText("Could not be loaded");
    expect(tiles).toHaveLength(2);
    const chart = screen.getByRole("region", { name: "Cost over time" });
    await userEvent.click(within(chart).getByRole("button", { name: "Retry" }));
    expect(await screen.findAllByText("Could not be loaded")).toHaveLength(2);
    replyWithData();
    const tile = screen.getAllByText("Could not be loaded")[0].parentElement!;
    await userEvent.click(within(tile).getByRole("button"));
    expect(
      await screen.findByRole("link", { name: /^Active people 12/ }),
    ).toBeInTheDocument();
  });

  it("asks for overdue payment only where billing is set up", async () => {
    vi.stubEnv("NEXT_PUBLIC_BILLING_PLAN_URL", "/billing/plan");
    replyEmpty();
    api.current.reply({
      "/billing/plan": { plan_name: "Pro", status: "past_due" },
    });
    render("billing_admin");
    expect(await screen.findByText("Payment is overdue")).toBeInTheDocument();
  });

  it("does not claim that all is well when a check failed", async () => {
    replyEmpty();
    api.current.reply({ "/admin/status": apiFailure(500) });
    render();
    expect(
      await screen.findByText("One check could not be loaded."),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Nothing needs your attention right now."),
    ).toBeNull();
  });

  it("does not report a healthy plan", async () => {
    vi.stubEnv("NEXT_PUBLIC_BILLING_PLAN_URL", "/billing/plan");
    api.current.reply({
      "/billing/plan": { plan_name: "Pro", status: "active" },
    });
    render("billing_admin");
    expect(
      await screen.findByText("Nothing needs your attention right now."),
    ).toBeInTheDocument();
  });
});

describe("links to every page", () => {
  it("does not repeat the navigation for those who see the figures", () => {
    render();
    expect(screen.queryByRole("region", { name: "All settings" })).toBeNull();
  });

  it("asks nothing and shows no figure for a role without those pages", async () => {
    render("developer");
    const links = screen.getByRole("region", { name: "All settings" });
    expect(
      within(links).getAllByRole("heading", { level: 3 }).length,
    ).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "API keys" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Members" })).toBeNull();
    expect(screen.queryByText("Needs attention")).toBeNull();
    expect(screen.queryByText("Estimated cost")).toBeNull();
    await waitFor(() => expect(api.current.calls.length).toBeGreaterThan(0));
    expect(
      api.current.calls.filter(({ path }) => path.startsWith("/admin/usage")),
    ).toEqual([]);
  });

  it("gives a reviewer the feedback to work through", async () => {
    api.current.reply({ "/feedback-review": { items: [], total: 1 } });
    render("reviewer");
    expect(await screen.findByText("1 new feedback entry")).toBeInTheDocument();
  });
});
