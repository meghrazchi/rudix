import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminUsagePage } from "@/components/admin/AdminUsagePage";
import { ApiClientError } from "@/lib/api/errors";

const m = vi.hoisted(() => ({
  role: "admin" as string,
  dash: vi.fn(),
  exp: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: m.role } },
  }),
}));
vi.mock("@/lib/api/admin-usage", () => ({
  getUsageDashboard: (q: unknown) => m.dash(q),
  exportUsageDashboard: (f: string, q: unknown) => m.exp(f, q),
  getUsageStageCosts: () =>
    Promise.resolve({ question_count: 0, cancelled_count: 0, stages: [] }),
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

function dash(over: Record<string, unknown> = {}) {
  return {
    totals: {
      questions_asked: 42,
      input_tokens: 1500,
      output_tokens: 300,
      estimated_cost_usd: 4.5,
      active_users: 7,
      documents: 120,
      indexed_documents: 110,
      indexing_jobs: 15,
      failed_indexing_jobs: 2,
      evaluation_runs: 8,
      agent_runs: 5,
      avg_confidence: 0.81,
      avg_latency_ms: 321,
    },
    series: [
      {
        period_start: "2026-05-14",
        period_end: "2026-05-16",
        questions_asked: 10,
        input_tokens: 100,
        output_tokens: 20,
        estimated_cost_usd: 0.3,
        active_users: 3,
        agent_runs: 1,
        evaluation_runs: 2,
        avg_latency_ms: 250,
      },
    ],
    top_users: [
      {
        user_id: "u-top",
        questions: 20,
        input_tokens: 800,
        output_tokens: 150,
        estimated_cost_usd: 2.1,
      },
    ],
    top_models: [
      {
        model_name: "gpt-x",
        event_count: 30,
        input_tokens: 1200,
        output_tokens: 250,
        estimated_cost_usd: 3.5,
      },
    ],
    feature_area_breakdown: { chat: 5, agent: 9 },
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminUsagePage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.role = "admin";
  m.dash.mockResolvedValue(dash());
});

describe("AdminUsagePage cov2", () => {
  it("renders series periods, breakdown ordering, top users and models", async () => {
    renderPage();
    await screen.findByText("gpt-x");
    expect(screen.getByText("2026-05-14 – 2026-05-16")).toBeInTheDocument();
    expect(screen.getByText("u-top")).toBeInTheDocument();
    const badges = screen.getAllByText(/^(agent|chat): \d+$/);
    expect(badges.map((b) => b.textContent)).toEqual(["agent: 9", "chat: 5"]);
  });

  it("omits the breakdown section when it is empty or absent", async () => {
    m.dash.mockResolvedValue(dash({ feature_area_breakdown: {} }));
    const first = renderPage();
    await screen.findByText("gpt-x");
    expect(screen.queryByText("Feature area breakdown")).toBeNull();
    first.unmount();
    m.dash.mockResolvedValue(dash({ feature_area_breakdown: undefined }));
    renderPage();
    await screen.findByText("gpt-x");
    expect(screen.queryByText("Feature area breakdown")).toBeNull();
  });

  it("shows loading, empty and error states", async () => {
    const user = userEvent.setup();
    m.dash.mockReturnValueOnce(new Promise(() => {}));
    const first = renderPage();
    expect(screen.getByText("Loading usage trends...")).toBeInTheDocument();
    expect(screen.getByText("Loading top users...")).toBeInTheDocument();
    expect(screen.getByText("Loading top models...")).toBeInTheDocument();
    first.unmount();

    m.dash.mockResolvedValue(
      dash({ series: [], top_users: [], top_models: [] }),
    );
    const second = renderPage();
    await screen.findByText("No usage events were recorded in this range.");
    expect(
      screen.getByText("No user data in the selected range."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("No model data in the selected range."),
    ).toBeInTheDocument();
    second.unmount();

    m.dash.mockRejectedValueOnce(apiError(500));
    renderPage();
    await screen.findAllByText("user-500");
    m.dash.mockResolvedValue(dash());
    await user.click(screen.getByRole("button", { name: /retry|try again/i }));
    await screen.findByText("gpt-x");
  });

  it("shows the forbidden state with request id on 403", async () => {
    m.dash.mockRejectedValue(apiError(403, "req-dash"));
    renderPage();
    await screen.findByText("Usage analytics unavailable");
    expect(screen.getByText(/req-dash/)).toBeInTheDocument();
  });

  it("restricts non-admin roles", () => {
    m.role = "member";
    renderPage();
    expect(screen.getByText("Admin usage restricted")).toBeInTheDocument();
    expect(m.dash).not.toHaveBeenCalled();
  });

  it("applies and resets filters including the feature area", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("gpt-x");
    await user.type(screen.getByPlaceholderText("UUID (optional)"), " u-1 ");
    await user.type(screen.getByPlaceholderText("e.g. gpt-4o"), "   ");
    await user.selectOptions(screen.getByLabelText("Feature area"), "agent");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() =>
      expect(m.dash).toHaveBeenLastCalledWith(
        expect.objectContaining({
          user_id: "u-1",
          model: undefined,
          feature_area: "agent",
        }),
      ),
    );
    await user.click(screen.getByRole("button", { name: "Reset" }));
    await waitFor(() =>
      expect(m.dash).toHaveBeenLastCalledWith(
        expect.objectContaining({
          user_id: undefined,
          feature_area: undefined,
        }),
      ),
    );
    expect(screen.getByLabelText("Feature area")).toHaveValue("all");
  });

  it("changes the date range", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("gpt-x");
    const select = screen.getByLabelText("Date range") as HTMLSelectElement;
    const other = Array.from(select.options).find(
      (o) => o.value !== select.value,
    );
    await user.selectOptions(select, other!.value);
    await waitFor(() => expect(m.dash.mock.calls.length).toBeGreaterThan(1));
  });

  it("exports with default and user-only filters", async () => {
    const user = userEvent.setup();
    Object.assign(URL, {
      createObjectURL: vi.fn(() => "blob:d"),
      revokeObjectURL: vi.fn(),
    });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    m.exp.mockResolvedValue(new Blob(["x"]));
    renderPage();
    await screen.findByText("gpt-x");
    await user.click(screen.getByRole("button", { name: "Export CSV" }));
    await waitFor(() => expect(m.exp).toHaveBeenCalledTimes(1));
    expect(m.exp.mock.calls[0][1]).toMatchObject({
      user_id: undefined,
      model: undefined,
      feature_area: undefined,
    });
    await user.type(screen.getByPlaceholderText("UUID (optional)"), "u-7");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    await user.click(screen.getByRole("button", { name: "Export CSV" }));
    await waitFor(() => expect(m.exp).toHaveBeenCalledTimes(2));
    expect(m.exp.mock.calls[1][1]).toMatchObject({ user_id: "u-7" });
    click.mockRestore();
  });

  it("exports csv and json with applied filters, and reports failures", async () => {
    const user = userEvent.setup();
    const create = vi.fn(() => "blob:u");
    const revoke = vi.fn();
    Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    m.exp.mockResolvedValue(new Blob(["x"]));
    renderPage();
    await screen.findByText("gpt-x");
    await user.type(screen.getByPlaceholderText("e.g. gpt-4o"), "gpt-x");
    await user.selectOptions(screen.getByLabelText("Feature area"), "chat");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    await user.click(screen.getByRole("button", { name: "Export CSV" }));
    await waitFor(() => expect(revoke).toHaveBeenCalledTimes(1));
    expect(m.exp).toHaveBeenLastCalledWith(
      "csv",
      expect.objectContaining({ model: "gpt-x", feature_area: "chat" }),
    );
    await user.click(screen.getByRole("button", { name: "Export JSON" }));
    await waitFor(() => expect(revoke).toHaveBeenCalledTimes(2));
    expect(m.exp).toHaveBeenLastCalledWith("json", expect.anything());
    expect(click).toHaveBeenCalledTimes(2);

    m.exp.mockRejectedValueOnce(new Error("nope"));
    await user.click(screen.getByRole("button", { name: "Export CSV" }));
    expect(
      await screen.findByText("Export failed. Please try again."),
    ).toBeInTheDocument();
    m.exp.mockReturnValueOnce(new Promise(() => {}));
    await user.click(screen.getByRole("button", { name: "Export JSON" }));
    expect((await screen.findAllByText("Exporting...")).length).toBe(2);
    click.mockRestore();
  });
});
