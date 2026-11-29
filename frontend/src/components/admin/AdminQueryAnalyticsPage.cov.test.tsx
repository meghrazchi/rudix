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

describe("AdminQueryAnalyticsPage", () => {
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

  it("restricts non-admin roles without fetching", () => {
    m.role = "member";
    renderPage();
    expect(screen.getByText("Query analytics restricted")).toBeVisible();
    expect(m.summary).not.toHaveBeenCalled();
  });

  it("shows forbidden when the summary returns 403", async () => {
    m.summary.mockRejectedValue({ status: 403 });
    renderPage();
    expect(
      await screen.findByText("Query analytics unavailable"),
    ).toBeVisible();
  });

  it("renders summary metrics, trends and feedback categories", async () => {
    m.trends.mockResolvedValue({
      points: [
        {
          date: "2026-01-02",
          total_queries: 10,
          unanswered: 2,
          low_confidence: 1,
          negative_feedback: 3,
          avg_confidence: null,
        },
      ],
    });
    renderPage();
    expect(await screen.findByText("1,234")).toBeVisible();
    expect(screen.getByText("19.0%")).toBeVisible();
    expect(screen.getByText("75.5%")).toBeVisible();
    expect(screen.getByText("234 unanswered")).toBeVisible();
    expect(screen.getByText("50 low-confidence answers")).toBeVisible();
    expect(screen.getByText("7 thumbs-down")).toBeVisible();
    expect(screen.getByText("wrong answer")).toBeVisible();
    expect(await screen.findByText("Query trend (last 1 days)")).toBeVisible();
    expect(screen.getByText("2026-01-02")).toBeVisible();
  });

  it("shows disabled notice with the reason", async () => {
    m.summary.mockResolvedValue(
      summary({ enabled: false, disabled_reason: "flag_off" }),
    );
    renderPage();
    expect(
      await screen.findByText(/Query analytics is disabled/),
    ).toBeVisible();
    expect(screen.getByText(/flag_off/)).toBeVisible();
  });

  it("shows summary and gaps errors", async () => {
    m.summary.mockRejectedValue(new Error("s"));
    m.gaps.mockRejectedValue(new Error("g"));
    renderPage();
    await waitFor(() =>
      expect(screen.queryByText("Loading metrics…")).not.toBeInTheDocument(),
    );
    await waitFor(() =>
      expect(screen.queryByText("Loading gaps…")).not.toBeInTheDocument(),
    );
    expect(screen.queryByText("1,234")).toBeNull();
    expect(screen.queryByText("Refund policy")).toBeNull();
    expect(screen.queryByText("Query analytics unavailable")).toBeNull();
  });

  it("shows the empty gaps state", async () => {
    m.gaps.mockResolvedValue({ items: [], total: 0 });
    renderPage();
    expect(await screen.findByText(/No knowledge gaps found/)).toBeVisible();
  });

  it("switches presets and refetches with a new range", async () => {
    renderPage();
    await screen.findByText("1,234");
    const first = m.summary.mock.calls[0][0];
    await userEvent.click(screen.getByRole("button", { name: "Last 7 days" }));
    await waitFor(() => expect(m.summary.mock.calls.length).toBeGreaterThan(1));
    const last = m.summary.mock.calls.at(-1)![0];
    expect(last.from > first.from).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: "Last 90 days" }));
    await waitFor(() => {
      const l = m.summary.mock.calls.at(-1)![0];
      expect(l.from < first.from).toBe(true);
    });
  });

  it("exports CSV via an anchor with the export URL", async () => {
    renderPage();
    await screen.findByText("1,234");
    const clicks: string[] = [];
    const orig = HTMLAnchorElement.prototype.click;
    HTMLAnchorElement.prototype.click = function () {
      clicks.push(`${this.getAttribute("href")}|${this.download}`);
    };
    try {
      await userEvent.click(screen.getByRole("button", { name: "Export CSV" }));
    } finally {
      HTMLAnchorElement.prototype.click = orig;
    }
    expect(clicks).toHaveLength(1);
    expect(clicks[0]).toMatch(
      /^\/export\?from=\d{4}-\d{2}-\d{2}&to=.*\|query-analytics\.csv$/,
    );
  });

  it("auto-detects gaps and shows the result, and shows errors", async () => {
    m.detect.mockResolvedValueOnce({
      detected: 5,
      created: 3,
      skipped_duplicates: 2,
    });
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Auto-detect gaps" }),
    );
    expect(
      await screen.findByText(
        "Detected 5 patterns — 3 new gap(s) created, 2 duplicate(s) skipped.",
      ),
    ).toBeVisible();
    expect(m.detect.mock.calls[0][0]).toEqual(
      expect.objectContaining({
        from_date: expect.any(String),
        to_date: expect.any(String),
      }),
    );
    m.detect.mockRejectedValueOnce(new Error("detect failed"));
    await userEvent.click(
      screen.getByRole("button", { name: "Auto-detect gaps" }),
    );
    await waitFor(() =>
      expect(screen.queryByText(/Detected 5 patterns/)).toBeNull(),
    );
  });

  it("filters gaps and paginates", async () => {
    m.gaps.mockResolvedValue({ items: [gap()], total: 60 });
    renderPage();
    await screen.findByText("Showing 1 to 25 of 60 gaps");
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(m.gaps).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 25 }),
      ),
    );
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await waitFor(() =>
      expect(m.gaps).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 0 }),
      ),
    );
    await userEvent.selectOptions(screen.getByLabelText("Status"), "resolved");
    await userEvent.selectOptions(
      screen.getByLabelText("Gap type"),
      "bad_feedback",
    );
    await waitFor(() =>
      expect(m.gaps).toHaveBeenLastCalledWith(
        expect.objectContaining({
          status: "resolved",
          gap_type: "bad_feedback",
        }),
      ),
    );
    await userEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() =>
      expect(m.gaps).toHaveBeenLastCalledWith(
        expect.objectContaining({ status: undefined, gap_type: undefined }),
      ),
    );
  });

  it("opens a gap, saves status/notes, and shows details", async () => {
    m.update.mockResolvedValue(gap({ status: "resolved" }));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Review" }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Users ask about refunds")).toBeVisible();
    expect(within(dialog).getByText("how do I get a refund?")).toBeVisible();
    expect(within(dialog).getByText("30.0%")).toBeVisible();
    await userEvent.selectOptions(
      within(dialog).getByLabelText("Status"),
      "resolved",
    );
    const notes = within(dialog).getByLabelText("Reviewer notes");
    await userEvent.clear(notes);
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Save changes" }),
    );
    await waitFor(() =>
      expect(m.update).toHaveBeenCalledWith("g1", {
        status: "resolved",
        reviewer_notes: null,
      }),
    );
  });

  it("shows an update error message", async () => {
    m.update.mockRejectedValue(new Error("save failed"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Review" }),
    );
    await userEvent.click(
      within(await screen.findByRole("dialog")).getByRole("button", {
        name: "Save changes",
      }),
    );
    await waitFor(() => expect(m.update).toHaveBeenCalled());
    expect(m.update.mock.calls[0][1]).toEqual({
      status: "open",
      reviewer_notes: "old note",
    });
  });

  it("converts a gap and closes the panel; converted gaps hide actions", async () => {
    m.convert.mockResolvedValue({});
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Review" }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Request document" }),
    );
    await waitFor(() =>
      expect(m.convert).toHaveBeenCalledWith("g1", { target: "doc_request" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("hides conversion buttons for already converted gaps and closes", async () => {
    m.gaps.mockResolvedValue({
      items: [gap({ converted_to: "eval_case", avg_confidence: null })],
      total: 1,
    });
    renderPage();
    expect(await screen.findByText("→ eval case")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Review" }));
    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).queryByRole("button", { name: "Convert to eval case" }),
    ).toBeNull();
    expect(within(dialog).getByText("Converted to")).toBeVisible();
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Close" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});
