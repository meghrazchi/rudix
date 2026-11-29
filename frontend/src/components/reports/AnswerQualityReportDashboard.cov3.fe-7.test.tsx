import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AnswerQualityReportDashboard } from "@/components/reports/AnswerQualityReportDashboard";

const mocks = vi.hoisted(() => ({
  answerQuality: null as unknown,
  getAnswerQualityDetail: vi.fn(),
}));

vi.mock("@/components/reports/ReportBackendData", () => ({
  useReportBackendData: () => ({ answerQuality: mocks.answerQuality }),
}));

vi.mock("@/lib/api/answer-quality", () => ({
  getAnswerQualityDetail: mocks.getAnswerQualityDetail,
}));

function row(overrides: Record<string, unknown>) {
  return {
    message_id: "m-1",
    question: "What is the leave policy?",
    user_name: "Dana",
    collection_name: "Handbook",
    source_name: "leave.pdf",
    confidence: 0.91,
    confidence_level: "high",
    citation_support_score: 0.8,
    warnings: [],
    feedback_status: "triaged",
    created_at: "2026-11-01T10:00:00Z",
    ...overrides,
  };
}

const report = {
  metrics: {
    total_questions: 12,
    average_confidence: 0.755,
    average_citation_support: 0.5,
    not_found_count: 1,
    missing_citations_count: 2,
    stale_source_warning_count: 3,
    source_conflict_count: 4,
    unsupported_claims_removed: 5,
  },
  trends: [],
  low_confidence_by_collection: [
    {
      collection_id: "c-1",
      collection_name: "Policies",
      low_confidence_count: 7,
    },
    {
      collection_id: null,
      collection_name: "Unfiled",
      low_confidence_count: 2,
    },
  ],
  bad_feedback_categories: [{ category: "wrong_source", count: 6 }],
  items: [
    row({}),
    row({
      message_id: "m-2",
      question: "How do I file expenses?",
      collection_name: null,
      source_name: null,
      confidence: 0.55,
      confidence_level: "medium",
      citation_support_score: null,
      warnings: ["stale_source", "source_conflict"],
      feedback_status: null,
    }),
    row({
      message_id: "m-3",
      question: "Who approves travel?",
      confidence: null,
      confidence_level: "low",
      warnings: ["missing_citations"],
    }),
  ],
  pagination: { total: 30 },
};

const fullDetail = {
  question: "Detail question",
  final_answer: "Detail answer",
  confidence_reasons: ["weak evidence", "old source"],
  warnings: ["stale_source"],
  sources: [
    {
      document_id: "d-1",
      document_name: "leave.pdf",
      page_number: 3,
      collection_name: "Handbook",
    },
    {
      document_id: "d-2",
      document_name: "notes.txt",
      page_number: null,
      collection_name: null,
    },
  ],
  feedback_category: "wrong_answer",
  feedback_comment: "Out of date",
  review_item_id: "r-1",
  related_evaluation_case_id: null,
};

function renderDashboard() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AnswerQualityReportDashboard />
    </QueryClientProvider>,
  );
}

function inspect(index: number) {
  fireEvent.click(screen.getAllByRole("button", { name: "Inspect" })[index]);
}

describe("AnswerQualityReportDashboard", () => {
  beforeEach(() => {
    mocks.answerQuality = report;
    mocks.getAnswerQualityDetail.mockReset();
    mocks.getAnswerQualityDetail.mockResolvedValue(fullDetail);
  });

  it("shows zeroed metrics and an empty table without report data", () => {
    mocks.answerQuality = null;
    renderDashboard();

    const metrics = screen.getByRole("region", {
      name: "Answer quality metrics",
    });
    expect(
      within(metrics).getByText("Average confidence").closest("article"),
    ).toHaveTextContent("—");
    expect(
      within(metrics).getByText("Questions").closest("article"),
    ).toHaveTextContent("0");
    expect(
      screen.getByText("Showing 0 of 0 permission-accessible answers."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Inspect" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("formats metrics, breakdowns and rows, and loads the trend chart", async () => {
    const { container } = renderDashboard();

    expect(screen.getByText("75.5%")).toBeInTheDocument();
    expect(screen.getByText("Policies").closest("li")).toHaveTextContent("7");
    expect(screen.getByText("Unfiled").closest("li")).toHaveTextContent("2");
    expect(screen.getByText("wrong source").closest("li")).toHaveTextContent(
      "6",
    );

    expect(screen.getByText("high · 91.0%")).toHaveClass("bg-emerald-100");
    expect(screen.getByText("medium · 55.0%")).toHaveClass("bg-amber-100");
    expect(screen.getByText("low · —")).toHaveClass("bg-rose-100");
    expect(
      screen.getByText("stale source, source conflict"),
    ).toBeInTheDocument();
    expect(screen.getByText("No cited source")).toBeInTheDocument();
    expect(
      screen.getByText("Showing 3 of 30 permission-accessible answers."),
    ).toBeInTheDocument();

    await waitFor(() =>
      expect(
        container.querySelector(".recharts-responsive-container"),
      ).toBeInTheDocument(),
    );
  });

  it("filters rows by the selected warning", () => {
    renderDashboard();

    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "missing_citations" },
    });

    expect(screen.getByText("Who approves travel?")).toBeInTheDocument();
    expect(
      screen.queryByText("What is the leave policy?"),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText("Showing 1 of 30 permission-accessible answers."),
    ).toBeInTheDocument();
  });

  it("opens the drawer with sources and review links, then closes it", async () => {
    renderDashboard();
    inspect(0);
    expect(screen.getByText("Loading answer details…")).toBeInTheDocument();

    expect(await screen.findByText("Detail answer")).toBeInTheDocument();
    expect(mocks.getAnswerQualityDetail).toHaveBeenCalledWith("m-1");
    const dialog = screen.getByRole("dialog", {
      name: "Answer quality details",
    });
    expect(
      within(dialog).getByText("weak evidence, old source"),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("stale source")).toBeInTheDocument();
    expect(
      within(dialog).getByText("leave.pdf · page 3 · Handbook"),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("notes.txt")).toBeInTheDocument();
    expect(
      within(dialog).getByText("wrong answer · Out of date"),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByRole("link", { name: "Open review task" }),
    ).toHaveAttribute("href", "/admin/feedback-review?item=r-1");
    expect(
      within(dialog).getByRole("link", { name: "Convert to evaluation case" }),
    ).toHaveAttribute("href", "/admin/feedback-review?item=r-1&action=convert");

    // A press inside the panel keeps the drawer open.
    fireEvent.mouseDown(dialog);
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    fireEvent.click(
      within(dialog).getByRole("button", { name: "Close details" }),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("closes the drawer on a backdrop press", async () => {
    renderDashboard();
    inspect(0);
    const dialog = await screen.findByRole("dialog");

    fireEvent.mouseDown(dialog.parentElement as HTMLElement);

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("links an existing evaluation case and shows empty-value fallbacks", async () => {
    mocks.getAnswerQualityDetail.mockResolvedValue({
      ...fullDetail,
      confidence_reasons: [],
      warnings: [],
      sources: [],
      feedback_category: null,
      feedback_comment: null,
      review_item_id: null,
      related_evaluation_case_id: "case-9",
    });
    renderDashboard();
    inspect(1);

    expect(await screen.findByText("No reason recorded")).toBeInTheDocument();
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("None")).toBeInTheDocument();
    expect(within(dialog).getByText("No feedback")).toBeInTheDocument();
    expect(
      within(dialog).getByRole("link", { name: "Open evaluation case" }),
    ).toHaveAttribute("href", "/evaluations?case=case-9");
    expect(
      within(dialog).queryByRole("link", { name: "Open review task" }),
    ).not.toBeInTheDocument();
  });

  it("renders no follow-up links without a review item or evaluation case", async () => {
    mocks.getAnswerQualityDetail.mockResolvedValue({
      ...fullDetail,
      review_item_id: null,
    });
    renderDashboard();
    inspect(0);

    await screen.findByText("Detail answer");
    expect(
      within(screen.getByRole("dialog")).queryByRole("link"),
    ).not.toBeInTheDocument();
  });

  it("reports an unavailable answer when the detail request fails", async () => {
    mocks.getAnswerQualityDetail.mockRejectedValue(new Error("403"));
    renderDashboard();
    inspect(0);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This answer is unavailable or you no longer have access to its sources.",
    );
  });
});
