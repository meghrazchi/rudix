import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminPage } from "@/components/admin/AdminPage";
import { ApiClientError } from "@/lib/api/errors";

const m = vi.hoisted(() => ({
  role: "admin" as string,
  usage: vi.fn(),
  analytics: vi.fn(),
  audit: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: m.role } },
  }),
}));
vi.mock("@/lib/api/admin-usage", () => ({
  getUsageSummary: (q: unknown) => m.usage(q),
  listAuditLogs: (q: unknown) => m.audit(q),
}));
vi.mock("@/lib/api/analytics", () => ({
  getAnalyticsSummary: (q: unknown) => m.analytics(q),
}));

function apiError(status: number, requestId: string | null = null) {
  return new ApiClientError({
    status,
    code: "unknown_error" as never,
    message: `m${status}`,
    details: null,
    requestId,
    userMessage: `user-${status}`,
    actionMessage: null,
    retryable: false,
  });
}

const usage = (over: Record<string, unknown> = {}) => ({
  totals: {
    input_tokens: 1500,
    output_tokens: 300,
    cost_usd: 4.5,
    event_count: 8,
    avg_confidence: 0.81,
    avg_latency_ms: 321,
  },
  series: [
    {
      period_start: "2026-05-14",
      period_end: "2026-05-15",
      input_tokens: 1,
      output_tokens: 2,
      cost_usd: 0.3,
      event_count: 1,
      avg_confidence: 0.9,
      avg_latency_ms: 250,
    },
    {
      period_start: "2026-05-16",
      period_end: "2026-05-16",
      input_tokens: 1,
      output_tokens: 2,
      cost_usd: 0.3,
      event_count: 1,
      avg_confidence: 0.9,
      avg_latency_ms: 250,
    },
  ],
  ...over,
});

const analytics = (over: Record<string, unknown> = {}) => ({
  generated_at: "2026-05-30T12:00:00Z",
  enabled: true,
  disabled_reason: null,
  total_events: 18,
  active_users: 5,
  activation: {
    signup_completed: 1,
    organization_created: 2,
    first_upload: 3,
    first_cited_answer: 4,
    funnel_completion_rate: 0.256,
  },
  feature_usage: { chat: 10, upload: 4 },
  ...over,
});

function item(i: number, over: Record<string, unknown> = {}) {
  return {
    audit_log_id: `a${i}`,
    action: `act.${i}`,
    resource_type: "doc",
    resource_id: i % 2 ? `r${i}` : null,
    request_id: i % 2 ? `req-${i}` : null,
    created_at: i === 3 ? "bad-date" : "2026-05-20T08:00:00Z",
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.role = "admin";
  m.usage.mockResolvedValue(usage());
  m.analytics.mockResolvedValue(analytics());
  m.audit.mockResolvedValue({ items: [item(1), item(2)], total: 2 });
});

describe("AdminPage cov2", () => {
  it("renders analytics funnel values, usage series and audit rows", async () => {
    renderPage();
    await screen.findByText("act.1");
    expect(screen.getByText("25.6%")).toBeInTheDocument();
    expect(screen.getByText("chat: 10")).toBeInTheDocument();
    expect(screen.getByText(/^Updated /)).toBeInTheDocument();
    expect(screen.getByText("2026-05-14 to 2026-05-15")).toBeInTheDocument();
    expect(screen.getByText("2026-05-16")).toBeInTheDocument();
    expect(
      screen.getByText(
        "doc:r1 • " + new Date("2026-05-20T08:00:00Z").toLocaleString(),
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "doc • " + new Date("2026-05-20T08:00:00Z").toLocaleString(),
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("req-1")).toBeInTheDocument();
    expect(screen.getByText("Showing 1-2 of 2")).toBeInTheDocument();
  });

  it("renders disabled analytics, null funnel rate and empty feature usage", async () => {
    m.analytics.mockResolvedValue(
      analytics({
        enabled: false,
        disabled_reason: null,
        activation: {
          signup_completed: 0,
          organization_created: 0,
          first_upload: 0,
          first_cited_answer: 0,
          funnel_completion_rate: null,
        },
        feature_usage: {},
      }),
    );
    renderPage();
    await screen.findByText("Analytics disabled");
    expect(screen.getByText("N/A", { selector: "p" })).toBeInTheDocument();
    expect(screen.getByText("No usage data yet.")).toBeInTheDocument();
  });

  it("shows the analytics disabled reason when provided", async () => {
    m.analytics.mockResolvedValue(
      analytics({ enabled: false, disabled_reason: "Turned off by admin" }),
    );
    renderPage();
    await screen.findByText("Turned off by admin");
  });

  it("shows analytics loading and error states", async () => {
    m.analytics.mockReturnValueOnce(new Promise(() => {}));
    const first = renderPage();
    expect(screen.getByText("Loading product analytics")).toBeInTheDocument();
    first.unmount();
    m.analytics.mockRejectedValue(apiError(500));
    renderPage();
    expect(await screen.findByText("user-500")).toBeInTheDocument();
  });

  it("shows loading placeholders for usage and audit", () => {
    m.usage.mockReturnValue(new Promise(() => {}));
    m.audit.mockReturnValue(new Promise(() => {}));
    renderPage();
    expect(screen.getByText("Loading usage trend...")).toBeInTheDocument();
    expect(screen.getByText("Loading recent activity...")).toBeInTheDocument();
  });

  it("shows empty usage and empty audit states", async () => {
    m.usage.mockResolvedValue(usage({ series: [] }));
    m.audit.mockResolvedValue({ items: [], total: 0 });
    renderPage();
    await screen.findByText("No usage events were recorded in this range.");
    expect(
      screen.getByText(
        "No audit events were found for the selected range and filters.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("Showing 0-0 of 0")).toBeInTheDocument();
  });

  it("shows metric card errors and retries usage and audit", async () => {
    const user = userEvent.setup();
    m.usage.mockRejectedValueOnce(apiError(500));
    m.audit.mockRejectedValueOnce(apiError(502));
    renderPage();
    await screen.findAllByText("Unable to load: user-500");
    expect(screen.getAllByText("Unable to load: user-502").length).toBe(1);
    const retries = screen.getAllByRole("button", { name: /retry|try again/i });
    expect(retries).toHaveLength(2);
    await user.click(retries[0]);
    await waitFor(() => expect(m.usage).toHaveBeenCalledTimes(2));
    await screen.findByText("act.1").catch(() => null);
    const auditRetry = screen.queryByRole("button", {
      name: /retry|try again/i,
    });
    if (auditRetry) await user.click(auditRetry);
    await waitFor(() => expect(m.audit).toHaveBeenCalledTimes(2));
  });

  it("shows the forbidden state with request id when the API denies usage or audit", async () => {
    m.usage.mockRejectedValue(apiError(403, "req-usage"));
    const first = renderPage();
    await screen.findByText("Admin analytics are unavailable");
    expect(screen.getByText(/req-usage/)).toBeInTheDocument();
    first.unmount();
    m.usage.mockResolvedValue(usage());
    m.audit.mockRejectedValue(apiError(403, "req-audit"));
    renderPage();
    await screen.findByText("Admin analytics are unavailable");
  });

  it("restricts non-admins", () => {
    m.role = "member";
    renderPage();
    expect(screen.getByText("Admin usage restricted")).toBeInTheDocument();
    expect(m.usage).not.toHaveBeenCalled();
  });

  it("applies and resets filters, trimming blanks to null", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("act.1");
    await user.type(
      screen.getByPlaceholderText("UUID (optional)"),
      "  user-9 ",
    );
    await user.type(
      screen.getByPlaceholderText("e.g. chat.query.completed"),
      "   ",
    );
    await user.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() =>
      expect(m.audit).toHaveBeenLastCalledWith(
        expect.objectContaining({
          user_id: "user-9",
          action: undefined,
          offset: 0,
        }),
      ),
    );
    expect(m.usage).toHaveBeenLastCalledWith(
      expect.objectContaining({ user_id: "user-9" }),
    );
    await user.click(screen.getByRole("button", { name: "Reset" }));
    await waitFor(() =>
      expect(m.audit).toHaveBeenLastCalledWith(
        expect.objectContaining({ user_id: undefined, action: undefined }),
      ),
    );
    expect(screen.getByPlaceholderText("UUID (optional)")).toHaveValue("");
  });

  it("changes the date range and resets paging", async () => {
    const user = userEvent.setup();
    m.audit.mockResolvedValue({
      items: Array.from({ length: 5 }, (_, i) => item(i + 1)),
      total: 45,
    });
    renderPage();
    await screen.findByText("act.1");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(m.audit).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 20 }),
      ),
    );
    expect(await screen.findByText("Showing 21-40 of 45")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Showing 41-45 of 45")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await waitFor(() =>
      expect(m.audit).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 20 }),
      ),
    );
    const select = screen.getByRole("combobox");
    const options = within(select).getAllByRole("option");
    await user.selectOptions(
      select,
      options[0].getAttribute("value") as string,
    );
    await waitFor(() =>
      expect(m.audit).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 0 }),
      ),
    );
  });
});
