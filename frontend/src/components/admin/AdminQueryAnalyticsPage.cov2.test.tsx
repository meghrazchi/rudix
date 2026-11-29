import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminQueryAnalyticsPage } from "@/components/admin/AdminQueryAnalyticsPage";

const m = vi.hoisted(() => ({
  role: "admin" as string,
  summary: vi.fn(),
  trends: vi.fn(),
  gaps: vi.fn(),
  update: vi.fn(),
  convert: vi.fn(),
  detect: vi.fn(),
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
        role: m.role,
      },
    },
  }),
}));

vi.mock("@/lib/api/query-analytics", () => ({
  buildQueryAnalyticsExportUrl: (q: { from: string; to: string }) =>
    `/export?from=${q.from}&to=${q.to}`,
  getQueryAnalyticsSummary: (q: unknown) => m.summary(q),
  getQueryAnalyticsTrends: (q: unknown) => m.trends(q),
  listKnowledgeGaps: (q: unknown) => m.gaps(q),
  updateKnowledgeGap: (id: string, b: unknown) => m.update(id, b),
  convertKnowledgeGap: (id: string, b: unknown) => m.convert(id, b),
  detectKnowledgeGaps: (b: unknown) => m.detect(b),
}));

const summary = (over: Record<string, unknown> = {}) => ({
  enabled: true,
  disabled_reason: null,
  total_queries: 1234,
  answered_queries: 1000,
  unanswered_queries: 234,
  low_confidence_queries: 50,
  negative_feedback_count: 7,
  unanswered_rate: 0.19,
  avg_confidence: 0.755,
  negative_feedback_rate: null,
  top_feedback_categories: [{ category: "wrong_answer", count: 4 }],
  top_feedback_reasons: [],
  ...over,
});

const gap = (over: Record<string, unknown> = {}) => ({
  gap_id: "g1",
  organization_id: "org-1",
  gap_type: "no_answer",
  topic_label: "Refund policy",
  description: "Users ask about refunds",
  gap_source: "no_answer_analysis",
  occurrence_count: 12,
  avg_confidence: 0.3,
  example_query: "how do I get a refund?",
  status: "open",
  converted_to: null,
  reviewer_notes: "old note",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  ...over,
});

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AdminQueryAnalyticsPage />
    </QueryClientProvider>,
  );
}

describe("AdminQueryAnalyticsPage cov2", () => {
  beforeEach(() => {
    m.role = "admin";
    for (const f of [
      m.summary,
      m.trends,
      m.gaps,
      m.update,
      m.convert,
      m.detect,
    ])
      f.mockReset();
    m.summary.mockResolvedValue(summary());
    m.trends.mockResolvedValue({ points: [] });
    m.gaps.mockResolvedValue({ items: [gap()], total: 1 });
  });

  it("renders every gap type label and status style in the table", async () => {
    m.gaps.mockResolvedValue({
      items: [
        gap({ gap_id: "a", gap_type: "no_answer", status: "open" }),
        gap({ gap_id: "b", gap_type: "low_confidence", status: "in_review" }),
        gap({ gap_id: "c", gap_type: "bad_feedback", status: "resolved" }),
        gap({ gap_id: "d", gap_type: "stale_citation", status: "dismissed" }),
        gap({ gap_id: "e", gap_type: "missing_source", status: "open" }),
        gap({ gap_id: "f", gap_type: "custom_kind", status: "open" }),
      ],
      total: 6,
    });
    renderPage();
    const table = await screen.findByRole("table");
    const t = within(table);
    expect(t.getByText("No answer")).toHaveClass("bg-rose-100");
    expect(t.getByText("Low confidence")).toHaveClass("bg-amber-100");
    expect(t.getByText("Bad feedback")).toHaveClass("bg-orange-100");
    expect(t.getByText("Stale citation")).toHaveClass("bg-sky-100");
    expect(t.getByText("Missing source")).toHaveClass("bg-violet-100");
    expect(t.getByText("custom_kind")).toHaveClass("bg-slate-100");
    expect(t.getByText(/in.review/i, { selector: "span" })).toHaveClass(
      "bg-blue-100",
    );
    expect(t.getByText(/resolved/i, { selector: "span" })).toHaveClass(
      "bg-emerald-100",
    );
    expect(t.getByText(/dismissed/i, { selector: "span" })).toHaveClass(
      "bg-slate-200",
    );
  });

  it("selects a gap by clicking its row", async () => {
    renderPage();
    await userEvent.click(await screen.findByText("Refund policy"));
    expect(await screen.findByRole("dialog")).toBeVisible();
  });

  it("hides optional detail sections and starts with empty notes", async () => {
    m.gaps.mockResolvedValue({
      items: [
        gap({ description: null, example_query: null, reviewer_notes: null }),
      ],
      total: 1,
    });
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Review" }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByText("Description")).toBeNull();
    expect(within(dialog).queryByText("Example query")).toBeNull();
    expect(within(dialog).getByLabelText("Reviewer notes")).toHaveValue("");
  });

  it("converts to an eval case and a review task", async () => {
    m.convert.mockResolvedValue({});
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Review" }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Convert to eval case" }),
    );
    await waitFor(() =>
      expect(m.convert).toHaveBeenCalledWith("g1", { target: "eval_case" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await userEvent.click(
      await screen.findByRole("button", { name: "Review" }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Create review task" }),
    );
    await waitFor(() =>
      expect(m.convert).toHaveBeenLastCalledWith("g1", {
        target: "review_task",
      }),
    );
  });

  it("shows the saving label while an update is pending", async () => {
    m.update.mockReturnValue(new Promise(() => {}));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Review" }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Save changes" }),
    );
    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("shows disabled analytics with the unknown fallback reason", async () => {
    m.summary.mockResolvedValue(
      summary({ enabled: false, disabled_reason: null }),
    );
    renderPage();
    expect(await screen.findByText(/unknown\./)).toBeVisible();
  });

  it("retries a failed summary and a failed gap list", async () => {
    m.summary.mockRejectedValueOnce(new Error("sum down"));
    m.gaps.mockRejectedValueOnce(new Error("gaps down"));
    renderPage();
    const retries = await screen.findAllByRole("button", {
      name: /retry|try again/i,
    });
    expect(retries).toHaveLength(2);
    await userEvent.click(retries[0]);
    await waitFor(() => expect(m.summary).toHaveBeenCalledTimes(2));
    const gapRetry = await screen.findByRole("button", {
      name: /retry|try again/i,
    });
    await userEvent.click(gapRetry);
    await waitFor(() => expect(m.gaps).toHaveBeenCalledTimes(2));
  });
});
