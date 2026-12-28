import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminUsageAdoptionPage } from "@/components/admin/AdminUsageAdoptionPage";
import type { AppRole } from "@/lib/auth-session";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api, search, replace } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
  search: { current: "" },
  replace: vi.fn(),
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/admin/insights/adoption",
  useRouter: () => ({ replace }),
  useSearchParams: () => new URLSearchParams(search.current),
}));

const SUMMARY = "/admin/usage-adoption/summary";
const CHARTS = "/admin/usage-adoption/charts";
const USERS = "/admin/usage-adoption/users";
const generated_at = "2026-12-25T08:00:00Z";
const summary = (over: Record<string, unknown> = {}) => ({
  active_users: 12,
  new_users: 3,
  returning_users: 9,
  questions_asked: 240,
  documents_uploaded: 31,
  collections_used: 1,
  connectors_used: 1,
  citation_clicks: 1,
  trust_panel_opens: 1,
  feedback_submitted: 1,
  saved_answers: 1,
  onboarding_completion_rate: 0.62,
  invitations_sent: 1,
  invitations_accepted: 1,
  generated_at,
  ...over,
});
const step = (name: string, reached: number, drop: number | null) => ({
  step: name,
  label: `Label ${name}`,
  users_reached: reached,
  drop_off_rate: drop,
});
const charts = (over: Record<string, unknown> = {}) => ({
  active_users_series: [
    { date: "2026-12-24", active_users: 4 },
    { date: "2026-12-25", active_users: 9 },
  ],
  questions_per_user: [
    { bucket: "1-5", user_count: 7 },
    { bucket: "6-20", user_count: 9 },
    { bucket: "51+", user_count: 1 },
  ],
  feature_usage: { documents: 5, chat: 40, custom: 1 },
  funnel: [
    step("signed_up", 20, null),
    step("asked_first_question", 10, 0.5),
    step("opened_citation", 9, 0.1),
    step("custom_step", 12, -0.33),
  ],
  account_funnel: [step("invited", 0, null)],
  role_adoption_comparison: [
    {
      role: "security_admin",
      user_count: 2,
      active_users: 1,
      questions_asked: 4,
      activation_rate: 0.5,
    },
    {
      role: "auditors",
      user_count: 1,
      active_users: 0,
      questions_asked: 0,
      activation_rate: null,
    },
  ],
  drop_off_points: [],
  generated_at,
  ...over,
});
const user = (id: string, over: Record<string, unknown> = {}) => ({
  user_id: id,
  name: `Name ${id}`,
  email: `${id}@example.com`,
  role: "member",
  last_active_at: "2026-12-23T08:00:00Z",
  questions_asked: 7,
  sources_used: 1,
  citation_clicks: 2,
  feedback_submitted: 3,
  saved_answers: 4,
  onboarding_status: "completed",
  ...over,
});

const render = (role: AppRole = "admin") =>
  renderWithProviders(<AdminUsageAdoptionPage />, {
    session: testSession(role),
  });

beforeEach(() => {
  search.current = "";
  replace.mockClear();
  vi.useFakeTimers({
    now: new Date("2026-12-25T10:00:00Z"),
    toFake: ["Date"],
  });
  api.current = createFakeApi();
  api.current.reply({
    [SUMMARY]: ({ query }: { query: { to: string } }) =>
      query.to === "2026-12-25" ? summary() : summary({ active_users: 10 }),
    [CHARTS]: charts(),
    [USERS]: {
      rows: [
        user("ana"),
        user("ben", {
          onboarding_status: "not_started",
          last_active_at: null,
        }),
      ],
      total: 60,
      page: 1,
      page_size: 25,
    },
  });
});

it("asks for nothing without the right role", () => {
  render("member");
  expect(screen.getByText("Admin access restricted")).toBeInTheDocument();
  expect(api.current.calls).toHaveLength(0);
});

describe("overview", () => {
  it("shows the figures, their change and what the charts say", async () => {
    render();
    const tile = (await screen.findByText("12")).closest("div")!.parentElement!;
    expect(tile).toHaveTextContent("Active people12+20%");
    expect(await screen.findByText("Most on Dec 25: 9 people.")).toBeVisible();
    expect(screen.getByText("Most people asked 6-20 questions.")).toBeVisible();
    expect(screen.getByText("Chat is used most.")).toBeVisible();
    const roles = screen.getByRole("region", { name: "Active people by role" });
    fireEvent.click(
      within(roles).getByRole("button", { name: "Show as table" }),
    );
    expect(within(roles).getByText("Security Admin")).toBeInTheDocument();
    expect(within(roles).getByText("auditors")).toBeInTheDocument();
    expect(
      screen.getByText("Onboarding completion").nextSibling,
    ).toHaveTextContent("62%");
  });

  it("keeps the role and own dates, and compares with as many days", async () => {
    render();
    await screen.findByText("12");
    fireEvent.change(screen.getByLabelText("Role"), {
      target: { value: "viewer" },
    });
    fireEvent.change(screen.getByLabelText("Period"), {
      target: { value: "custom" },
    });
    fireEvent.change(screen.getByLabelText("From"), {
      target: { value: "2026-12-11" },
    });
    // An unfinished date keeps the last one.
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("To"), {
      target: { value: "2026-12-20" },
    });
    await waitFor(() =>
      expect(api.current.callsTo(SUMMARY).map((call) => call.query)).toEqual(
        expect.arrayContaining([
          { from: "2026-12-11", to: "2026-12-20", role: "viewer" },
          { from: "2026-12-01", to: "2026-12-10", role: "viewer" },
        ]),
      ),
    );
    fireEvent.change(screen.getByLabelText("Period"), {
      target: { value: "7d" },
    });
    expect(screen.queryByLabelText("From")).toBeNull();
    expect(replace).toHaveBeenCalledWith("/admin/insights/adoption?period=7d", {
      scroll: false,
    });
  });

  it("invents nothing for a new organization", async () => {
    api.current.reply({
      [SUMMARY]: summary({
        active_users: 0,
        onboarding_completion_rate: null,
      }),
      [CHARTS]: charts({
        active_users_series: [{ date: "2026-12-25", active_users: 0 }],
        questions_per_user: [{ bucket: "1-5", user_count: 0 }],
        feature_usage: {},
        role_adoption_comparison: [],
      }),
    });
    render();
    await screen.findByText("Questions per person");
    await waitFor(() =>
      expect(screen.getAllByText("No data yet")).toHaveLength(8),
    );
    expect(
      screen.getByText("Onboarding completion").nextSibling,
    ).toHaveTextContent("-");
  });

  it("retries the figures and the charts on their own", async () => {
    api.current.reply({
      [SUMMARY]: apiFailure(500),
      [CHARTS]: apiFailure(500),
    });
    render();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [CHARTS]: charts() });
    fireEvent.click(retry);
    expect(await screen.findByText("Chat is used most.")).toBeInTheDocument();
    api.current.reply({ [SUMMARY]: summary() });
    fireEvent.click(screen.getAllByRole("button", { name: "Try again" })[0]);
    expect(await screen.findByText("12")).toBeInTheDocument();
  });
});

describe("first steps", () => {
  beforeEach(() => {
    search.current = "tab=steps";
  });

  it("counts everybody and marks the largest loss", async () => {
    render();
    const question = await screen.findByTestId("funnel-asked_first_question");
    expect(question).toHaveTextContent("Asked a first question10 people-50%");
    expect(within(question).getByText("-50%")).toHaveClass("text-app-danger");
    expect(
      within(screen.getByTestId("funnel-opened_citation")).getByText("-10%"),
    ).not.toHaveClass("text-app-danger");
    // More people than in the step before is no loss.
    expect(screen.getByTestId("funnel-custom_step")).toHaveTextContent(
      /^Label custom_step12 people$/,
    );
    expect(screen.getByText("No invitations yet.")).toBeInTheDocument();
    expect(api.current.callsTo(CHARTS)[0].query).toEqual({});
  });

  it("follows the role and retries", async () => {
    api.current.reply({ [CHARTS]: apiFailure(500) });
    render();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [CHARTS]: charts() });
    fireEvent.click(retry);
    await screen.findByTestId("funnel-signed_up");
    fireEvent.change(screen.getByLabelText("Role"), {
      target: { value: "member" },
    });
    await waitFor(() =>
      expect(api.current.callsTo(CHARTS).at(-1)?.query).toEqual({
        role: "member",
      }),
    );
    fireEvent.change(screen.getByLabelText("Role"), { target: { value: "" } });
    expect(await screen.findByTestId("funnel-signed_up")).toBeInTheDocument();
  });
});

describe("people", () => {
  const REMIND = "POST /admin/usage-adoption/users/ben/onboarding-reminder";
  beforeEach(() => {
    search.current = "tab=people";
  });

  it("lists people in pages and starts again with another role", async () => {
    render();
    const row = await screen.findByRole("row", { name: /Name ana/ });
    expect(row).toHaveTextContent("Member2 days ago7Completed");
    expect(screen.getByRole("row", { name: /Name ben/ })).toHaveTextContent(
      "Member-7Not started",
    );
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() =>
      expect(api.current.callsTo(USERS).at(-1)?.query.page).toBe("2"),
    );
    fireEvent.change(screen.getByLabelText("Role"), {
      target: { value: "owner" },
    });
    await waitFor(() =>
      expect(api.current.callsTo(USERS).at(-1)?.query).toEqual({
        from: "2026-11-26",
        to: "2026-12-25",
        role: "owner",
        page: "1",
        page_size: "25",
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Columns" }));
    for (const name of [
      "Sources used",
      "Sources opened",
      "Feedback",
      "Saved answers",
    ]) {
      fireEvent.click(screen.getByRole("checkbox", { name }));
    }
    expect(screen.getByRole("row", { name: /Name ana/ })).toHaveTextContent(
      "71234Completed",
    );
  });

  it("reminds only people who have not finished, once", async () => {
    render();
    const open = async (name: string) =>
      fireEvent.click(
        await screen.findByRole("button", { name: `Actions for ${name}` }),
      );
    await open("Name ana");
    expect(screen.queryByRole("button", { name: "Send reminder" })).toBeNull();
    expect(screen.getByRole("link", { name: "View activity" })).toHaveAttribute(
      "href",
      "/admin/security/audit-log",
    );
    fireEvent.keyDown(document, { key: "Escape" });

    await open("Name ben");
    fireEvent.click(screen.getByRole("button", { name: "Send reminder" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The reminder for Name ben was not sent.",
    );
    api.current.reply({ [REMIND]: { sent: true } });
    await open("Name ben");
    fireEvent.click(screen.getByRole("button", { name: "Send reminder" }));
    expect(await screen.findByText("Reminder sent")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    await open("Name ben");
    expect(screen.queryByRole("button", { name: "Send reminder" })).toBeNull();
  });

  it("retries, and says when nobody matches", async () => {
    api.current.reply({ [USERS]: apiFailure(500) });
    render();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({
      [USERS]: { rows: [], total: 0, page: 1, page_size: 25 },
    });
    fireEvent.click(retry);
    expect(
      await screen.findByText("Nobody matches these filters"),
    ).toBeInTheDocument();
  });

  it("downloads the filtered list", async () => {
    vi.stubGlobal(
      "URL",
      Object.assign(URL, {
        createObjectURL: () => "blob:x",
        revokeObjectURL: vi.fn(),
      }),
    );
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    api.current.reply({ "/admin/usage-adoption/export": new Blob(["x"]) });
    render();
    await screen.findByRole("row", { name: /Name ana/ });
    const download = async () => {
      fireEvent.click(screen.getByRole("button", { name: "Download" }));
      fireEvent.click(screen.getByRole("button", { name: "As a table (CSV)" }));
    };
    await download();
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    fireEvent.change(screen.getByLabelText("Role"), {
      target: { value: "viewer" },
    });
    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "As a table (CSV)" }),
      ).toBeNull(),
    );
    await download();
    await waitFor(() => expect(click).toHaveBeenCalledTimes(2));
    expect(
      api.current
        .callsTo("/admin/usage-adoption/export")
        .map((call) => call.query.role),
    ).toEqual([undefined, "viewer"]);
  });
});
