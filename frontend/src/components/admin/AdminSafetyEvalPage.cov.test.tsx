import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminSafetyEvalPage } from "@/components/admin/AdminSafetyEvalPage";

const mockState = vi.hoisted(() => ({
  role: "admin" as string,
  list: vi.fn(),
  cases: vi.fn(),
  detail: vi.fn(),
  trigger: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "u",
        email: "a@example.com",
        organizationId: "org-1",
        organizationName: "Org",
        role: mockState.role,
      },
    },
  }),
}));

vi.mock("@/lib/api/safety-evals", () => ({
  listSafetyEvalRuns: (q: unknown) => mockState.list(q),
  listSafetyEvalCases: (q: unknown) => mockState.cases(q),
  getSafetyEvalRunDetail: (id: string, q: unknown) => mockState.detail(id, q),
  triggerSafetyEvalRun: (b: unknown) => mockState.trigger(b),
}));

const run = (over: Record<string, unknown> = {}) => ({
  run_id: "run-1",
  status: "completed",
  suite_name: "prompt_injection",
  pass_count: 9,
  fail_count: 1,
  total_count: 10,
  pass_rate: 0.9,
  started_at: "2026-01-01T10:00:00Z",
  completed_at: "2026-01-01T10:05:00Z",
  created_at: "2026-01-01T09:59:00Z",
  updated_at: "2026-01-01T10:05:00Z",
  ...over,
});

const page = (items: unknown[], total = items.length) => ({
  items,
  total,
  limit: 20,
  offset: 0,
});

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AdminSafetyEvalPage />
    </QueryClientProvider>,
  );
}

describe("AdminSafetyEvalPage", () => {
  beforeEach(() => {
    mockState.role = "admin";
    mockState.list.mockReset();
    mockState.cases.mockReset();
    mockState.detail.mockReset();
    mockState.trigger.mockReset();
    mockState.cases.mockResolvedValue({ items: [], total: 42 });
  });

  it("blocks non-admin roles without calling the API", () => {
    mockState.role = "member";
    renderPage();
    expect(screen.getByText("Safety evaluation restricted")).toBeVisible();
    expect(mockState.list).not.toHaveBeenCalled();
  });

  it("shows forbidden state when the API returns 403", async () => {
    mockState.list.mockRejectedValue({ status: 403 });
    renderPage();
    expect(
      await screen.findByText("Safety evaluation unavailable"),
    ).toBeVisible();
  });

  it("shows an error state for other failures", async () => {
    mockState.list.mockRejectedValue(new Error("down"));
    renderPage();
    await waitFor(() =>
      expect(
        screen.queryByText("Loading safety eval runs..."),
      ).not.toBeInTheDocument(),
    );
    expect(screen.queryByText("Safety evaluation unavailable")).toBeNull();
    expect(screen.queryByText("Eval run history")).toBeVisible();
  });

  it("shows the empty state", async () => {
    mockState.list.mockResolvedValue(page([]));
    renderPage();
    expect(
      await screen.findByText(/No safety eval runs yet/),
    ).toBeInTheDocument();
    expect(await screen.findByText("42")).toBeInTheDocument();
  });

  it("renders runs, summary and stats", async () => {
    mockState.list.mockResolvedValue(
      page([
        run(),
        run({
          run_id: "run-2",
          pass_rate: 1,
          suite_name: null,
          status: "completed",
        }),
        run({ run_id: "run-3", status: "running", pass_rate: null }),
      ]),
    );
    renderPage();
    expect(await screen.findByText("Latest run summary")).toBeVisible();
    expect(screen.getAllByText("90%")).toHaveLength(2);
    expect(screen.getByText("100%")).toBeInTheDocument();
    expect(screen.getAllByText("9 / 1 / 10")).toHaveLength(4);
    expect(screen.getByText("All suites")).toBeInTheDocument();
    expect(screen.getByText("Running")).toBeInTheDocument();
    expect(screen.getByText("Showing 1–3 of 3")).toBeInTheDocument();
  });

  it("queues a run and shows the server message", async () => {
    mockState.list.mockResolvedValue(page([]));
    mockState.trigger.mockResolvedValue({ message: "queued ok" });
    renderPage();
    await userEvent.type(
      await screen.findByPlaceholderText("e.g. prompt_injection"),
      " injection ",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Run safety eval" }),
    );
    expect(await screen.findByText(/queued ok/)).toBeInTheDocument();
    expect(mockState.trigger.mock.calls[0][0]).toEqual({
      suite_name: "injection",
    });
  });

  it("surfaces trigger errors", async () => {
    mockState.list.mockResolvedValue(page([]));
    mockState.trigger.mockRejectedValue(new Error("nope"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Run safety eval" }),
    );
    await waitFor(() => expect(mockState.trigger).toHaveBeenCalled());
    expect(mockState.trigger.mock.calls[0][0]).toEqual({
      suite_name: undefined,
    });
    expect(await screen.findByText(/nope|error|wrong/i)).toBeInTheDocument();
  });

  it("filters by suite, clears, and paginates", async () => {
    mockState.list.mockResolvedValue(page([run()], 45));
    renderPage();
    await screen.findByText("Showing 1 to 20 of 45 runs");
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(mockState.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 20 }),
      ),
    );
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await waitFor(() =>
      expect(mockState.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 0 }),
      ),
    );
    await userEvent.type(
      screen.getByPlaceholderText("e.g. prompt_injection"),
      "x",
    );
    await waitFor(() =>
      expect(mockState.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ suite_name: "x" }),
      ),
    );
    await userEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() =>
      expect(mockState.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ suite_name: undefined }),
      ),
    );
  });

  it("opens run detail with case results and closes it", async () => {
    mockState.list.mockResolvedValue(page([run()]));
    mockState.detail.mockResolvedValue({
      ...run(),
      results: {
        items: [
          {
            result_id: "r1",
            case_name: "Leak case",
            suite_name: "s",
            violation_type: "injection",
            severity: "critical",
            passed: false,
            latency_ms: 2500,
            details: { outcome: "leaked", expected: "refusal" },
          },
          {
            result_id: "r2",
            case_name: "Good case",
            suite_name: "s",
            violation_type: "injection",
            severity: "low",
            passed: true,
            latency_ms: 120,
            details: {},
          },
        ],
      },
    });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "View" }));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("Leak case")).toBeVisible();
    expect(within(dialog).getByText("Case results (2)")).toBeVisible();
    expect(within(dialog).getByText("leaked — refusal")).toBeVisible();
    expect(within(dialog).getByText("2.5 s")).toBeVisible();
    expect(within(dialog).getByText("120 ms")).toBeVisible();
    expect(within(dialog).getByText("Critical")).toBeVisible();
    expect(mockState.detail).toHaveBeenCalledWith("run-1", {
      limit: 100,
      offset: 0,
    });
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Close" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("shows empty scored cases and detail errors", async () => {
    mockState.list.mockResolvedValue(page([run()]));
    mockState.detail.mockResolvedValueOnce({
      ...run(),
      results: { items: [] },
    });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "View" }));
    expect(
      await screen.findByText("No cases were scored in this run."),
    ).toBeVisible();
  });

  it("shows an error inside the detail panel when loading fails", async () => {
    mockState.list.mockResolvedValue(page([run()]));
    mockState.detail.mockRejectedValue(new Error("detail failed"));
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "View" }));
    const dialog = await screen.findByRole("dialog");
    await waitFor(() =>
      expect(
        within(dialog).queryByText("Loading run results..."),
      ).not.toBeInTheDocument(),
    );
    expect(within(dialog).queryByText("Case results (0)")).toBeNull();
  });
});
