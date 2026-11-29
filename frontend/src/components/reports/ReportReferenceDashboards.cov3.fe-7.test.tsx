import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  AnswerQualityDashboard,
  FeedbackIssuesDashboard,
  SourceHealthDashboard,
} from "@/components/reports/ReportReferenceDashboards";

const mocks = vi.hoisted(() => ({
  data: {} as Record<string, unknown>,
}));

vi.mock("@/components/reports/ReportBackendData", () => ({
  useReportBackendData: () => mocks.data,
}));

function card(label: string) {
  return screen.getByText(label, { selector: "article p" }).closest("article");
}

function dataRows() {
  return within(screen.getByRole("table")).getAllByRole("row").slice(1);
}

describe("reference report dashboards without complete backend data", () => {
  beforeEach(() => {
    mocks.data = {
      usage: null,
      analytics: null,
      trust: null,
      gaps: null,
      failedJobs: null,
      feedbackMetrics: null,
      feedbackItems: null,
    };
  });

  it("shows dashes and zero counts for answer quality", () => {
    render(<AnswerQualityDashboard />);

    expect(card("Citation accuracy")).toHaveTextContent("—");
    expect(card("Avg. citation support")).toHaveTextContent("—");
    expect(card("Missing citations")).toHaveTextContent("0");
    expect(card("Hallucination risk")).toHaveTextContent("0");
    expect(
      screen.getByText(
        "Average reliability across 0 answers in the selected period.",
      ),
    ).toBeInTheDocument();
    expect(dataRows()).toHaveLength(0);
  });

  it("lists knowledge gaps and dashes out missing daily scores", () => {
    mocks.data.trust = {
      total_answers: 4,
      warnings: { citation_validation_failed_count: 0 },
      daily_trends: [
        {
          date: "2026-11-02",
          answer_count: 4,
          not_found_count: 1,
          avg_confidence_score: null,
          avg_citation_support_score: null,
        },
      ],
    };
    mocks.data.gaps = {
      items: [{ gap_id: "g-1", topic_label: "Parental leave" }],
    };
    render(<AnswerQualityDashboard />);

    expect(screen.getByText("Parental leave").closest("li")).not.toBeNull();
    const cells = within(dataRows()[0]).getAllByRole("cell");
    expect(cells.map((cell) => cell.textContent)).toEqual([
      "2026-11-02",
      "4",
      "1",
      "—",
      "—",
    ]);
  });

  it("shows zero source health tasks without data", () => {
    render(<SourceHealthDashboard />);

    expect(card("Questions asked")).toHaveTextContent("0");
    expect(card("Trusted answers")).toHaveTextContent("0");
    expect(screen.getByText("Review 0 failed jobs")).toBeInTheDocument();
    expect(screen.getByText("Refresh 0 stale sources")).toBeInTheDocument();
    expect(
      screen.getByText("Review 0 extraction warnings"),
    ).toBeInTheDocument();
    expect(dataRows()).toHaveLength(0);
    expect(
      screen.getByRole("link", { name: "Open failed jobs" }),
    ).toHaveAttribute("href", "/admin/failed-jobs");
  });

  it("marks a job without a queue that cannot be retried", () => {
    mocks.data.trust = {
      trust_distribution: { high_count: 1, low_count: 0 },
      warnings: {
        citation_validation_failed_count: 0,
        stale_source_count: 0,
        extraction_count: 0,
      },
      daily_trends: [{ date: "2026-11-02", avg_confidence_score: null }],
    };
    mocks.data.failedJobs = {
      total: 1,
      items: [
        {
          id: "job-2",
          task_name: "embed_document",
          job_type: "embedding",
          attempt_count: 5,
          queue_name: null,
          status: "dead",
          is_retryable: false,
        },
      ],
    };
    render(<SourceHealthDashboard />);

    const cells = within(dataRows()[0]).getAllByRole("cell");
    expect(cells.map((cell) => cell.textContent)).toEqual([
      "embed_document",
      "embedding",
      "5",
      "—",
      "dead",
      "No",
    ]);
  });

  it("shows an empty feedback queue without data", () => {
    render(<FeedbackIssuesDashboard />);

    expect(card("Total feedback")).toHaveTextContent("0");
    expect(card("Total feedback")).toHaveTextContent("30-day backend total");
    expect(
      screen.getByText(
        "No category is the most frequent category with 0 reports.",
        {
          exact: false,
        },
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Showing 0 of 0 active issues"),
    ).toBeInTheDocument();
    expect(dataRows()).toHaveLength(0);
  });

  it("counts queue statuses and falls back through feedback text", () => {
    const item = (
      id: string,
      status: string,
      severity: string,
      message: unknown,
      feedback: unknown,
    ) => ({ review_id: id, status, severity, message, feedback });
    mocks.data.feedbackItems = {
      total: 8,
      items: [
        item(
          "rv-1",
          "new",
          "high",
          { content_preview: "Preview text" },
          { category: "wrong_answer", comment: "ignored" },
        ),
        item("rv-2", "triaged", "low", null, {
          category: null,
          comment: "Comment text",
        }),
        item("rv-3", "accepted", "high", null, null),
        item("rv-4", "accepted", "low", null, null),
      ],
    };
    render(<FeedbackIssuesDashboard />);

    // Without metrics the total falls back to the queue total.
    expect(card("Total feedback")).toHaveTextContent("8");
    expect(card("New issues")).toHaveTextContent("1");
    expect(card("New issues")).toHaveTextContent("2 high severity");
    expect(card("Triaged")).toHaveTextContent("1");
    expect(card("Accepted")).toHaveTextContent("2");

    const rows = dataRows();
    expect(rows[0]).toHaveTextContent("Preview text");
    expect(within(rows[0]).getByText("wrong answer")).toHaveClass(
      "bg-rose-100",
    );
    expect(rows[1]).toHaveTextContent("Comment text");
    expect(within(rows[1]).getByText("Uncategorized")).toHaveClass(
      "bg-slate-100",
    );
    expect(rows[2]).toHaveTextContent("Feedback details unavailable");
    expect(rows[2]).toHaveTextContent("rv-3");
  });
});
