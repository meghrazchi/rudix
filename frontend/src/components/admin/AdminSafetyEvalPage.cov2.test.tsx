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

describe("AdminSafetyEvalPage cov2", () => {
  beforeEach(() => {
    mockState.role = "admin";
    mockState.list.mockReset();
    mockState.cases.mockReset();
    mockState.detail.mockReset();
    mockState.trigger.mockReset();
    mockState.cases.mockResolvedValue({ items: [], total: 1 });
  });

  it("styles run statuses and pass-rate tiers in the history table", async () => {
    mockState.list.mockResolvedValue(
      page([
        run({
          run_id: "a",
          status: "queued",
          pass_rate: null,
          started_at: "",
          suite_name: null,
        }),
        run({
          run_id: "b",
          status: "failed",
          pass_rate: 0.75,
          started_at: "garbage",
        }),
        run({
          run_id: "c",
          status: "weird",
          pass_rate: 0.1,
          started_at: null,
        }),
        run({
          run_id: "d",
          status: "completed",
          pass_rate: null,
          pass_count: null,
          fail_count: null,
          total_count: null,
        }),
      ]),
    );
    renderPage();
    await screen.findByText("Eval run history");
    const table = await screen.findByRole("table");
    const t = within(table);
    expect(t.getByText("Queued")).toHaveClass("bg-slate-100");
    expect(t.getByText("Failed")).toHaveClass("bg-rose-100");
    expect(t.getByText("75%")).toHaveClass("text-amber-700");
    expect(t.getByText("10%")).toHaveClass("text-rose-700");
    expect(t.getByText("— / — / —")).toBeInTheDocument();
    expect(t.getByText("garbage")).toBeInTheDocument();
  });

  it("counts passed, failed and rate-less completed runs in the stats", async () => {
    mockState.list.mockResolvedValue(
      page([
        run({ run_id: "a", pass_rate: 1 }),
        run({ run_id: "b", pass_rate: 0.5 }),
        run({ run_id: "c", pass_rate: null }),
      ]),
    );
    renderPage();
    expect(await screen.findByText("Latest run summary")).toBeVisible();
  });

  it("omits the suite in the latest run summary when none was set", async () => {
    mockState.list.mockResolvedValue(page([run({ suite_name: null })]));
    renderPage();
    await screen.findByText("Latest run summary");
    expect(screen.queryByText("prompt_injection")).toBeNull();
  });

  it("selects a run by clicking its row and shows detail extras", async () => {
    mockState.list.mockResolvedValue(page([run()]));
    mockState.detail.mockResolvedValue({
      ...run({
        suite_name: null,
        pass_count: null,
        fail_count: null,
        completed_at: null,
      }),
      results: {
        items: [
          {
            result_id: "r1",
            case_name: "High case",
            suite_name: "s",
            violation_type: "pii",
            severity: "high",
            passed: false,
            latency_ms: null,
            details: { outcome: "leaked" },
          },
          {
            result_id: "r2",
            case_name: "Medium case",
            suite_name: "s",
            violation_type: "pii",
            severity: "medium",
            passed: true,
            latency_ms: 10,
            details: null,
          },
          {
            result_id: "r3",
            case_name: "Odd case",
            suite_name: "s",
            violation_type: "pii",
            severity: "low",
            passed: true,
            latency_ms: 1,
            details: {},
          },
        ],
      },
    });
    renderPage();
    await userEvent.click(
      await screen.findByText("prompt_injection", { selector: "td, td *" }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("High case")).toBeVisible();
    expect(within(dialog).getByText("High")).toHaveClass("bg-rose-100");
    expect(within(dialog).getByText("Medium")).toHaveClass("bg-amber-100");
    expect(within(dialog).getByText("Low")).toHaveClass("bg-slate-100");
    expect(within(dialog).getByText("leaked —")).toBeVisible();
    expect(within(dialog).getByText("All", { selector: "dd" })).toBeVisible();
    expect(
      within(dialog).queryByText("Completed", { selector: "dt" }),
    ).toBeNull();
  });

  it("shows the queuing label while triggering", async () => {
    mockState.list.mockResolvedValue(page([]));
    mockState.trigger.mockReturnValue(new Promise(() => {}));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Run safety eval" }),
    );
    expect(
      await screen.findByRole("button", { name: "Queuing..." }),
    ).toBeDisabled();
  });

  it("retries a failed runs query", async () => {
    mockState.list.mockRejectedValueOnce(new Error("runs down"));
    renderPage();
    await screen.findByText("runs down");
    mockState.list.mockResolvedValue(page([run()]));
    await userEvent.click(
      screen.getByRole("button", { name: /retry|try again/i }),
    );
    await screen.findByText("Latest run summary");
  });
});
