import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminUsagePage } from "@/components/admin/AdminUsagePage";
import type { AppRole } from "@/lib/auth-session";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api, search } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
  search: { current: "" },
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));
vi.mock("next/navigation", async (original) => ({
  ...(await original<object>()),
  usePathname: () => "/admin/insights/usage",
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(search.current),
}));

const USAGE = "/admin/usage/dashboard";
const STAGES = "/admin/usage/stage-costs";
const amounts = {
  input_tokens: 1500,
  output_tokens: 500,
  estimated_cost_usd: 4,
};
const totals = {
  ...amounts,
  questions_asked: 20,
  active_users: 6,
  documents: 9,
  indexed_documents: 8,
  total_chunks: 77,
  indexing_jobs: 5,
  failed_indexing_jobs: 1,
  evaluation_runs: 2,
  agent_runs: 3,
  api_calls: 4,
  avg_confidence: 0.81,
  avg_latency_ms: 2300,
};
const usage = (over: Record<string, unknown> = {}) => ({
  totals,
  series: [
    {
      period_start: "2026-12-20",
      period_end: "2026-12-20",
      questions_asked: 20,
      active_users: 6,
      agent_runs: 3,
      evaluation_runs: 2,
      avg_latency_ms: 2300,
      ...amounts,
    },
    {
      period_start: "2026-12-21",
      period_end: "2026-12-27",
      questions_asked: 1,
      active_users: 1,
      agent_runs: 0,
      evaluation_runs: 0,
      avg_latency_ms: null,
      ...amounts,
    },
  ],
  top_users: [
    { user_id: "11111111-aaaa", questions: 12, ...amounts },
    { user_id: "99999999-bbbb", questions: 8, ...amounts },
  ],
  top_models: [{ model_name: "gpt-x", event_count: 30, ...amounts }],
  feature_area_breakdown: { chat: 75, custom: 25, api: 0 },
  provider_breakdown: [],
  credential_source_breakdown: [],
  ...over,
});
const members = {
  items: [
    { member_id: "m1", user_id: "11111111-aaaa", name: "Dana", email: "d@x.y" },
    { member_id: "m2", user_id: null, name: "Invited", email: "i@x.y" },
  ],
  total: 2,
  limit: 200,
  offset: 0,
};
const stage = (name: string, over: Record<string, unknown> = {}) => ({
  stage: name,
  prompt_tokens: 1000,
  completion_tokens: 500,
  cached_tokens: 400,
  call_count: 6,
  cache_write_tokens: 9,
  cost_usd: 0.3,
  estimated: false,
  run_count: 5,
  ...over,
});
const stageCosts = (over: Record<string, unknown> = {}) => ({
  question_count: 10,
  cancelled_count: 1,
  unrecorded_breakdown_count: 2,
  total_cost_usd: 0.4,
  cost_per_question_usd: 0.04,
  stages: [
    stage("mystery", { cost_usd: 0.1, estimated: true, cached_tokens: 0 }),
    stage("generate"),
    stage("retrieve", {
      cost_usd: null,
      prompt_tokens: 35,
      completion_tokens: 0,
    }),
  ],
  plans: [
    {
      plan_key: "business",
      question_count: 9,
      cost_usd: 0.4,
      cost_per_question_usd: 0.044,
    },
    {
      plan_key: "manual",
      question_count: 1,
      cost_usd: null,
      cost_per_question_usd: null,
    },
  ],
  ...over,
});

const render = (role: AppRole = "admin") =>
  renderWithProviders(<AdminUsagePage />, { session: testSession(role) });

beforeEach(() => {
  search.current = "";
  vi.stubEnv("NEXT_PUBLIC_TEAM_MEMBERS_LIST_URL", "/team/members");
  vi.useFakeTimers({
    now: new Date("2026-12-25T10:00:00Z"),
    toFake: ["Date"],
  });
  api.current = createFakeApi();
  api.current.reply({
    "/team/members": members,
    [USAGE]: ({ query }: { query: { to: string } }) =>
      query.to === "2026-12-25"
        ? usage()
        : usage({
            totals: { ...totals, estimated_cost_usd: 8, avg_latency_ms: null },
          }),
    [STAGES]: stageCosts(),
  });
});

describe("AdminUsagePage overview", () => {
  it("compares the key figures with the period before", async () => {
    render();
    expect(await screen.findByText("$4.00")).toBeInTheDocument();
    expect(screen.getByText("-50%")).toBeInTheDocument();
    expect(screen.getByText("2.3 sec")).toBeInTheDocument();
    expect(
      screen.getByText("gpt-x causes 100% of the model cost."),
    ).toBeVisible();
    expect(screen.getByText("Chat causes 75% of the activity.")).toBeVisible();
    expect(
      screen.getByText("Average confidence").nextSibling,
    ).toHaveTextContent("81%");
    expect(api.current.callsTo(USAGE).map((call) => call.query)).toEqual([
      {
        from: "2026-11-26",
        to: "2026-12-25",
        granularity: "day",
        feature_area: "all",
      },
      expect.objectContaining({ from: "2026-10-27", to: "2026-11-25" }),
    ]);
  });

  it("asks for weeks over 90 days and leaves unknown figures open", async () => {
    search.current = "period=90d";
    api.current.reply({
      [USAGE]: ({ query }: { query: { to: string } }) =>
        query.to === "2026-12-25"
          ? usage({
              totals: { ...totals, avg_latency_ms: null, avg_confidence: null },
              top_models: [],
              feature_area_breakdown: undefined,
            })
          : apiFailure(500),
    });
    render();
    expect(await screen.findByText(/Most in the week of/)).toBeInTheDocument();
    expect(screen.getAllByText("No data yet")).toHaveLength(3);
    expect(
      screen.getByText("Average confidence").nextSibling,
    ).toHaveTextContent("-");
    expect(api.current.callsTo(USAGE)[0].query.granularity).toBe("week");
  });

  it("says that nothing was used, and retries after a failure", async () => {
    api.current.reply({ [USAGE]: apiFailure(500) });
    render();
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    api.current.reply({ [USAGE]: usage({ series: [] }) });
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(
      await screen.findByText("Nothing was used in this period"),
    ).toBeInTheDocument();
  });
});

describe("AdminUsagePage access", () => {
  it("asks for nothing without the right role", () => {
    render("member");
    expect(screen.getByText("Admin usage restricted")).toBeInTheDocument();
    expect(api.current.callsTo(USAGE)).toHaveLength(0);
  });

  it("explains a refusal of the server", async () => {
    api.current.reply({ [USAGE]: apiFailure(403) });
    render("owner");
    expect(await screen.findByText("Admin usage restricted")).toBeVisible();
  });
});

describe("AdminUsagePage filters", () => {
  const lastQuery = () => {
    const now = api.current
      .callsTo(USAGE)
      .filter((call) => call.query.to === "2026-12-25");
    return now[now.length - 1].query;
  };

  it("filters by area, person and model, and removes a filter again", async () => {
    render();
    await screen.findByText("$4.00");
    fireEvent.change(screen.getByLabelText("Feature area"), {
      target: { value: "agent" },
    });
    await waitFor(() => expect(lastQuery().feature_area).toBe("agent"));

    fireEvent.click(screen.getByRole("button", { name: "Filters" }));
    const person = await screen.findByRole("option", { name: "Dana" });
    fireEvent.change(person.parentElement!, {
      target: { value: "11111111-aaaa" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: "Model" }), {
      target: { value: " gpt-x " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() =>
      expect(lastQuery()).toMatchObject({
        user_id: "11111111-aaaa",
        model: "gpt-x",
        feature_area: "agent",
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Remove filter Dana" }));
    await waitFor(() => expect(lastQuery()).not.toHaveProperty("user_id"));
    expect(lastQuery().model).toBe("gpt-x");

    fireEvent.click(screen.getByRole("button", { name: "Filters" }));
    fireEvent.change(screen.getByRole("combobox", { name: "Person" }), {
      target: { value: "" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: "Model" }), {
      target: { value: "" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull(),
    );
  });

  it("takes a user ID when the member list is not available", async () => {
    api.current.reply({ "/team/members": apiFailure(403) });
    render();
    await screen.findByText("$4.00");
    fireEvent.click(screen.getByRole("button", { name: "Filters" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Person" }), {
      target: { value: "99999999-bbbb" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(
      await screen.findByRole("button", { name: "Remove filter 99999999" }),
    ).toBeInTheDocument();
  });

  it("narrows the page to a chosen person or model", async () => {
    search.current = "tab=people";
    render();
    fireEvent.click(await screen.findByRole("button", { name: "Dana" }));
    await waitFor(() => expect(lastQuery().user_id).toBe("11111111-aaaa"));
    fireEvent.click(await screen.findByRole("button", { name: "gpt-x" }));
    await waitFor(() => expect(lastQuery().model).toBe("gpt-x"));
    // Someone who is not in the member list keeps a short ID.
    expect(
      await screen.findByRole("button", { name: "99999999" }),
    ).toBeVisible();
  });

  it("offers a retry for the people and the dates", async () => {
    api.current.reply({ [USAGE]: apiFailure(500) });
    search.current = "tab=people";
    const { unmount } = render();
    const [retry] = await screen.findAllByRole("button", { name: "Retry" });
    const before = api.current.callsTo(USAGE).length;
    fireEvent.click(retry);
    await waitFor(() =>
      expect(api.current.callsTo(USAGE).length).toBeGreaterThan(before),
    );
    unmount();
    search.current = "tab=dates";
    render();
    api.current.reply({ [USAGE]: usage() });
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Dec 20")).toBeInTheDocument();
  });
});

describe("AdminUsagePage by date", () => {
  it("lists the newest first, with more columns on demand", async () => {
    search.current = "tab=dates";
    render();
    expect(await screen.findByText("Dec 21 - Dec 27")).toBeInTheDocument();
    const table = screen.getByRole("table", { name: "Usage by date" });
    expect(within(table).getAllByRole("row")[1]).toHaveTextContent("Dec 21");
    fireEvent.click(screen.getByRole("button", { name: "Columns" }));
    for (const name of ["Response time", "Agent runs", "Evaluation runs"]) {
      fireEvent.click(screen.getByRole("checkbox", { name }));
    }
    expect(within(table).getByText("2.3 sec")).toBeInTheDocument();
    for (const name of ["Response time", "Period"]) {
      fireEvent.click(within(table).getByRole("button", { name }));
    }
    expect(within(table).getAllByRole("row")[1]).toHaveTextContent("Dec 20");
  });
});

describe("AdminUsagePage download", () => {
  it("downloads the shown window, and says when it fails", async () => {
    const createObjectURL = vi.fn(() => "blob:x");
    vi.stubGlobal(
      "URL",
      Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }),
    );
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    render();
    await screen.findByText("$4.00");
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    fireEvent.click(screen.getByRole("button", { name: "As data (JSON)" }));
    expect(
      await screen.findByText("The download did not work. Please try again."),
    ).toBeInTheDocument();

    api.current.reply({ "/admin/usage/export": new Blob(["x"]) });
    fireEvent.click(screen.getByRole("button", { name: "As a table (CSV)" }));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    const link = click.mock.contexts[0] as HTMLAnchorElement;
    expect(link.download).toBe("usage-2026-11-26-2026-12-25.csv");
    const exports = api.current.callsTo("/admin/usage/export");
    expect(exports[1].query).toMatchObject({
      format: "csv",
      from: "2026-11-26",
      to: "2026-12-25",
    });
    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "As a table (CSV)" }),
      ).toBeNull(),
    );
  });
});

describe("AdminUsagePage cost per question", () => {
  beforeEach(() => {
    search.current = "tab=steps";
  });

  it("shows steps, plans and the share of cached input", async () => {
    render();
    expect(
      await screen.findByText("Answer generation causes 75%."),
    ).toBeVisible();
    // 400 of 2000 prompt tokens; the embedding step does not count.
    expect(screen.getByText("20%")).toBeInTheDocument();
    const steps = screen.getByRole("table", { name: "Steps of an answer" });
    expect(within(steps).getByText("mystery")).toBeInTheDocument();
    expect(within(steps).getByText("$0.10 (estimated)")).toBeInTheDocument();
    expect(within(steps).getByText("Query embeddings")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Columns" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Runs" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Cache writes" }));
    for (const name of ["Step", "Cost", "Calls", "Runs", "Cache writes"]) {
      fireEvent.click(within(steps).getByRole("button", { name }));
    }
    const plans = screen.getByRole("table", {
      name: "Cost per question by plan",
    });
    expect(within(plans).getByText("business")).toBeInTheDocument();
    expect(
      within(plans).getByRole("row", { name: /Manual plan/ }),
    ).toHaveTextContent("Manual plan1--");
    expect(
      screen.getByText(/2 questions were answered before per-stage tracking/),
    ).toBeInTheDocument();
    expect(api.current.callsTo(STAGES)[0].query).toEqual({
      from: "2026-11-26",
      to: "2026-12-25",
    });
  });

  it("leaves unknown amounts open", async () => {
    api.current.reply({
      [STAGES]: stageCosts({
        total_cost_usd: null,
        cost_per_question_usd: null,
        unrecorded_breakdown_count: 0,
        stages: undefined,
        plans: undefined,
      }),
    });
    render();
    expect(
      await screen.findByText("No provider reported a cost for this range."),
    ).toBeInTheDocument();
    // Cost per question, total cost, cached share and two charts.
    expect(screen.getAllByText("No data yet")).toHaveLength(5);
    expect(screen.queryByText(/answered before/)).toBeNull();
  });

  it("explains an empty period, a refusal and a failure", async () => {
    api.current.reply({
      [STAGES]: stageCosts({ question_count: 0, cancelled_count: 0 }),
    });
    const { unmount } = render();
    expect(
      await screen.findByText("No chat activity in this range"),
    ).toBeInTheDocument();
    unmount();
    api.current.reply({ [STAGES]: apiFailure(403) });
    const refused = render();
    expect(await screen.findByText("Stage costs unavailable")).toBeVisible();
    refused.unmount();
    api.current.reply({ [STAGES]: apiFailure(500) });
    render();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [STAGES]: stageCosts() });
    fireEvent.click(retry);
    expect(await screen.findByText("Cost per step")).toBeInTheDocument();
  });
});
