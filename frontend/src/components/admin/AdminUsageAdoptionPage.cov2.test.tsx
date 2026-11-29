import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminUsageAdoptionPage } from "@/components/admin/AdminUsageAdoptionPage";

const m = vi.hoisted(() => ({
  role: "admin" as string,
  summary: vi.fn(),
  charts: vi.fn(),
  users: vi.fn(),
  exportCsv: vi.fn(),
  remind: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: m.role } },
  }),
}));
vi.mock("@/components/admin/AdminBarChartsLazy", () => ({
  HorizontalBarChart: ({
    data,
    formatValue,
  }: {
    data: Array<{ label: string; value: number }>;
    formatValue?: (v: number) => string;
  }) => (
    <ul data-testid="chart">
      {data.map((d) => (
        <li key={d.label}>
          {formatValue
            ? `${d.label}=${formatValue(d.value)}`
            : `${d.label}=${d.value}`}
        </li>
      ))}
    </ul>
  ),
}));
vi.mock("@/lib/api/usage-adoption", () => ({
  getUsageAdoptionSummary: (q: unknown) => m.summary(q),
  getUsageAdoptionCharts: (q: unknown) => m.charts(q),
  listUsageAdoptionUsers: (q: unknown) => m.users(q),
  exportUsageAdoption: (q: unknown) => m.exportCsv(q),
  sendOnboardingReminder: (id: string) => m.remind(id),
}));

const summary = {
  active_users: 12,
  new_users: 4,
  returning_users: 8,
  questions_asked: 42,
  documents_uploaded: 5,
  collections_used: 2,
  connectors_used: 1,
  citation_clicks: 9,
  trust_panel_opens: 3,
  feedback_submitted: 6,
  saved_answers: 2,
  onboarding_completion_rate: null,
  invitations_sent: 3,
  invitations_accepted: 1,
  generated_at: "x",
};

const charts = {
  active_users_series: [{ date: "2026-08-19", active_users: 5 }],
  questions_per_user: [{ bucket: "1-4", user_count: 3 }],
  feature_usage: { chat: 10 },
  funnel: [
    { step: "s", label: "Signed up", users_reached: 12, drop_off_rate: null },
  ],
  account_funnel: [],
  role_adoption_comparison: [
    {
      role: "admin",
      user_count: 1,
      active_users: 2,
      questions_asked: 1,
      activation_rate: null,
    },
  ],
  drop_off_points: [
    { step: "a", label: "Upload", users_reached: 2, drop_off_rate: 0.4 },
    { step: "b", label: "Ask", users_reached: 1, drop_off_rate: null },
  ],
  generated_at: "x",
};

function userRow(over: Record<string, unknown> = {}) {
  return {
    user_id: "u1",
    name: "Ada",
    email: "ada@x.com",
    role: "member",
    last_active_at: null,
    questions_asked: 1,
    sources_used: 2,
    citation_clicks: 3,
    feedback_submitted: 4,
    saved_answers: 5,
    onboarding_status: "not_started",
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminUsageAdoptionPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.role = "admin";
  m.summary.mockResolvedValue(summary);
  m.charts.mockResolvedValue(charts);
  m.users.mockResolvedValue({
    rows: [userRow()],
    total: 1,
    page: 1,
    page_size: 25,
  });
});

describe("AdminUsageAdoptionPage cov2", () => {
  it("renders null completion rate, drop-off percentages and date fallbacks", async () => {
    m.users.mockResolvedValue({
      rows: [
        userRow({
          onboarding_status: "in_progress",
          last_active_at: "garbage",
        }),
        userRow({
          user_id: "u2",
          name: "Bob",
          onboarding_status: "completed",
          last_active_at: "2026-08-01T00:00:00Z",
        }),
        userRow({ user_id: "u3", name: "Cy", last_active_at: null }),
      ],
      total: 3,
      page: 1,
      page_size: 25,
    });
    renderPage();
    await screen.findByText("Bob");
    expect(screen.getByText("Upload=40%")).toBeInTheDocument();
    expect(screen.getByText("Ask=0%")).toBeInTheDocument();
    expect(screen.getByText("garbage")).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("In progress")).toHaveClass("bg-amber-100");
    expect(screen.getByText("Completed")).toHaveClass("bg-emerald-100");
    expect(screen.getAllByText("Not started")[0]).toHaveClass("bg-rose-100");
    // completed rows have no reminder button
    expect(
      screen.getAllByRole("button", { name: "Send reminder" }),
    ).toHaveLength(2);
  });

  it("formats a numeric completion rate", async () => {
    m.summary.mockResolvedValue({
      ...summary,
      onboarding_completion_rate: 0.5,
    });
    renderPage();
    expect(await screen.findByText("50%")).toBeInTheDocument();
  });

  it("omits summary and charts when their queries fail", async () => {
    m.summary.mockRejectedValue(new Error("s"));
    m.charts.mockRejectedValue(new Error("c"));
    renderPage();
    await screen.findByText("Ada");
    expect(screen.queryByText("Active users", { selector: "p" })).toBeNull();
    expect(screen.queryByTestId("chart")).toBeNull();
  });

  it("sends reminders and shows sent, pending and error states", async () => {
    const user = userEvent.setup();
    m.users.mockResolvedValue({
      rows: [userRow(), userRow({ user_id: "u2", name: "Bob" })],
      total: 2,
      page: 1,
      page_size: 25,
    });
    m.remind.mockResolvedValueOnce({});
    m.remind.mockRejectedValueOnce(new Error("mail down"));
    renderPage();
    await screen.findByText("Bob");
    const buttons = screen.getAllByRole("button", { name: "Send reminder" });
    await user.click(buttons[0]);
    expect(
      await screen.findByRole("button", { name: "Reminder sent" }),
    ).toBeDisabled();
    expect(m.remind).toHaveBeenCalledWith("u1");
    await user.click(screen.getByRole("button", { name: "Send reminder" }));
    expect(await screen.findByText("mail down")).toBeInTheDocument();
    m.remind.mockReturnValue(new Promise(() => {}));
    await user.click(screen.getByRole("button", { name: "Send reminder" }));
    expect(
      await screen.findByRole("button", { name: "Sending…" }),
    ).toBeDisabled();
  });

  it("filters by role from a row action and by dates", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Ada");
    await user.click(screen.getByRole("button", { name: "View team usage" }));
    await waitFor(() =>
      expect(m.users).toHaveBeenLastCalledWith(
        expect.objectContaining({ role: "member", page: 1 }),
      ),
    );
    await user.click(screen.getByRole("button", { name: "member" }));
    fireEvent.change(screen.getByLabelText("From"), {
      target: { value: "2026-01-01" },
    });
    fireEvent.change(screen.getByLabelText("To"), {
      target: { value: "2026-02-01" },
    });
    await waitFor(() =>
      expect(m.users).toHaveBeenLastCalledWith(
        expect.objectContaining({ from: "2026-01-01", to: "2026-02-01" }),
      ),
    );
    expect(m.summary).toHaveBeenLastCalledWith(
      expect.objectContaining({
        from: "2026-01-01",
        to: "2026-02-01",
        role: "member",
      }),
    );
  });

  it("paginates users", async () => {
    const user = userEvent.setup();
    m.users.mockResolvedValue({
      rows: [userRow()],
      total: 60,
      page: 1,
      page_size: 25,
    });
    renderPage();
    await screen.findByText("Ada");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(m.users).toHaveBeenLastCalledWith(
        expect.objectContaining({ page: 2 }),
      ),
    );
    expect(
      await screen.findByText("60 total — page 2 of 3"),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Prev" }));
    await waitFor(() =>
      expect(m.users).toHaveBeenLastCalledWith(
        expect.objectContaining({ page: 1 }),
      ),
    );
  });

  it("shows empty and error user states with retry, and refreshes", async () => {
    const user = userEvent.setup();
    m.users.mockResolvedValueOnce({
      rows: [],
      total: 0,
      page: 1,
      page_size: 25,
    });
    renderPage();
    await screen.findByText("No users match the current filters.");
    m.users.mockRejectedValue(new Error("users down"));
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    await screen.findByText("users down");
    m.users.mockResolvedValue({
      rows: [userRow()],
      total: 1,
      page: 1,
      page_size: 25,
    });
    await user.click(screen.getByRole("button", { name: /retry|try again/i }));
    await screen.findByText("Ada");
    const before = m.summary.mock.calls.length;
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() =>
      expect(m.summary.mock.calls.length).toBeGreaterThan(before),
    );
  });

  it("exports csv and reports export failures", async () => {
    const user = userEvent.setup();
    Object.assign(URL, {
      createObjectURL: vi.fn(() => "blob:a"),
      revokeObjectURL: vi.fn(),
    });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    m.exportCsv.mockResolvedValueOnce(new Blob(["x"]));
    renderPage();
    await screen.findByText("Ada");
    await user.click(screen.getByRole("button", { name: "Export" }));
    await waitFor(() =>
      expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:a"),
    );
    m.exportCsv.mockRejectedValueOnce(new Error("export broke"));
    await user.click(screen.getByRole("button", { name: "Export" }));
    expect(await screen.findByText("export broke")).toBeInTheDocument();
    click.mockRestore();
  });

  it("renders the account funnel with known and custom steps", async () => {
    m.charts.mockResolvedValue({
      ...charts,
      account_funnel: [
        {
          step: "invited",
          label: "Invited",
          users_reached: 10,
          drop_off_rate: null,
        },
        {
          step: "first_login",
          label: "ignored",
          users_reached: 4,
          drop_off_rate: 0.6,
        },
        {
          step: "custom_step",
          label: "Custom label",
          users_reached: 1,
          drop_off_rate: 0.75,
        },
      ],
    });
    renderPage();
    const invited = await screen.findByTestId("account-funnel-invited");
    expect(invited).toHaveTextContent("10");
    expect(screen.getByTestId("account-funnel-first_login")).toHaveTextContent(
      "4",
    );
    expect(screen.getByTestId("account-funnel-custom_step")).toHaveTextContent(
      "Custom label",
    );
    expect(screen.getByTestId("account-funnel-custom_step")).toHaveTextContent(
      "75",
    );
    expect(screen.queryByText("ignored")).toBeNull();
  });

  it("shows the account funnel loading, empty and retryable error states", async () => {
    const user = userEvent.setup();
    m.charts.mockReturnValueOnce(new Promise(() => {}));
    const first = renderPage();
    expect(screen.getByText("Loading charts…")).toBeInTheDocument();
    first.unmount();

    m.charts.mockResolvedValueOnce({
      ...charts,
      account_funnel: [
        {
          step: "invited",
          label: "Invited",
          users_reached: 0,
          drop_off_rate: null,
        },
      ],
    });
    const second = renderPage();
    await screen.findByText("Ada");
    await waitFor(() =>
      expect(screen.queryByTestId("account-funnel-invited")).toBeNull(),
    );
    second.unmount();

    m.charts.mockRejectedValueOnce(new Error("charts down"));
    renderPage();
    await screen.findByText("charts down");
    m.charts.mockResolvedValue(charts);
    await user.click(screen.getByRole("button", { name: /retry|try again/i }));
    await waitFor(() => expect(m.charts).toHaveBeenCalledTimes(4));
  });

  it("filters by the role select", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Ada");
    await user.selectOptions(screen.getByLabelText("Role"), "reviewer");
    await waitFor(() =>
      expect(m.users).toHaveBeenLastCalledWith(
        expect.objectContaining({ role: "reviewer" }),
      ),
    );
  });

  it("restricts non-admin roles", () => {
    m.role = "member";
    renderPage();
    expect(m.users).not.toHaveBeenCalled();
  });
});
