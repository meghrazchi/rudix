import { render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  KnowledgeGapsDashboard,
  PermissionsAccessDashboard,
  PersonalReportsOverview,
  UsageAdoptionDashboard,
} from "@/components/reports/ReportOperationalDashboards";

const mocks = vi.hoisted(() => ({
  data: {} as Record<string, unknown>,
}));

vi.mock("@/components/reports/ReportBackendData", () => ({
  useReportBackendData: () => mocks.data,
}));

function kpi(label: string) {
  return screen.getByText(label, { selector: "article p" }).closest("article");
}

function dataRows() {
  return within(screen.getByRole("table")).getAllByRole("row").slice(1);
}

async function waitForCharts(container: HTMLElement, count: number) {
  await waitFor(() =>
    expect(
      container.querySelectorAll(".recharts-responsive-container"),
    ).toHaveLength(count),
  );
}

describe("operational report dashboards", () => {
  beforeEach(() => {
    mocks.data = {
      usage: null,
      analytics: null,
      conflicts: null,
      gaps: null,
    };
  });

  it("links the three personal reports", () => {
    render(<PersonalReportsOverview />);

    expect(
      screen
        .getAllByRole("link", { name: "Open report" })
        .map((link) => link.getAttribute("href")),
    ).toEqual([
      "/reports/answer-quality",
      "/reports/usage-adoption",
      "/reports/feedback-issues",
    ]);
  });

  it("derives usage KPIs and the top user table", async () => {
    mocks.data.usage = {
      totals: { questions_asked: 1500, active_users: 4, agent_runs: 2 },
      series: [
        { period_start: "2026-11-01", questions_asked: 10, active_users: 2 },
      ],
      feature_area_breakdown: { chat: 60 },
      top_users: [{ user_id: "user-7", questions: 2500 }],
    };
    const { container } = render(<UsageAdoptionDashboard />);

    expect(kpi("Questions asked")).toHaveTextContent("1.5K");
    expect(kpi("Questions per user")).toHaveTextContent("375.0");
    expect(kpi("Agent runs")).toHaveTextContent("2");
    expect(dataRows()).toHaveLength(1);
    expect(dataRows()[0]).toHaveTextContent("user-7");
    expect(dataRows()[0]).toHaveTextContent("2.5K");
    expect(dataRows()[0]).toHaveTextContent("Active");
    await waitForCharts(container, 2);
  });

  it("shows zero usage and no rows without usage data", () => {
    render(<UsageAdoptionDashboard />);

    expect(kpi("Questions asked")).toHaveTextContent("0");
    expect(kpi("Questions per user")).toHaveTextContent("0");
    expect(dataRows()).toHaveLength(0);
  });

  it("splits conflicts by severity and labels each row", async () => {
    const conflict = (
      id: string,
      severity: string,
      status: string,
      extra: Record<string, unknown> = {},
    ) => ({
      id,
      severity,
      status,
      conflict_summary: `Summary ${id}`,
      conflict_type: "grant_deny",
      resource_type: "document",
      resource_id: null,
      ...extra,
    });
    mocks.data.conflicts = {
      total: 9,
      items: [
        conflict("a", "blocking", "open", { resource_id: "doc-1" }),
        conflict("b", "security_risk", "investigating"),
        conflict("c", "warning", "resolved", {
          conflict_summary: null,
          conflict_type: "stale_grant",
        }),
        conflict("d", "info", "dismissed"),
      ],
    };
    const { container } = render(<PermissionsAccessDashboard />);

    expect(kpi("Open conflicts")).toHaveTextContent("9");
    expect(kpi("Blocking conflicts")).toHaveTextContent("2");
    expect(kpi("Warnings")).toHaveTextContent("1");
    expect(kpi("Loaded conflicts")).toHaveTextContent("4");
    expect(
      screen.getByText(/^2 access rules can expose or hide sources/),
    ).toBeInTheDocument();

    const rows = dataRows();
    expect(rows[0]).toHaveTextContent("document · doc-1");
    expect(within(rows[0]).getByText("Blocking")).toHaveClass("bg-rose-100");
    expect(within(rows[1]).getByText("Security risk")).toHaveClass(
      "bg-rose-100",
    );
    expect(rows[1]).toHaveTextContent("Investigating");
    expect(rows[2]).toHaveTextContent("stale_grant");
    expect(within(rows[2]).getByText("Warning")).toHaveClass("bg-amber-100");
    expect(within(rows[3]).getByText("Info")).toHaveClass("bg-slate-100");
    expect(rows[3]).toHaveTextContent("Dismissed");
    expect(
      screen.getByRole("link", { name: "View full access report" }),
    ).toHaveAttribute("href", "/admin/permissions-access");
    await waitForCharts(container, 1);
  });

  it("shows zero conflicts without conflict data", () => {
    render(<PermissionsAccessDashboard />);

    expect(kpi("Open conflicts")).toHaveTextContent("0");
    expect(kpi("Loaded conflicts")).toHaveTextContent("0");
    expect(dataRows()).toHaveLength(0);
  });

  it("recommends a source for the leading knowledge gap", async () => {
    mocks.data.analytics = { unanswered_queries: 11 };
    mocks.data.gaps = {
      total: 6,
      items: [
        {
          gap_id: "g-1",
          topic_label: "Expense policy",
          occurrence_count: 4,
          collection_id: "col-1",
          gap_type: "low_confidence",
          example_query: "How do I claim?",
          status: "open",
        },
        {
          gap_id: "g-2",
          topic_label: "Travel",
          occurrence_count: 2,
          collection_id: null,
          gap_type: "unanswered",
          example_query: null,
          status: "in_review",
        },
      ],
    };
    const { container } = render(<KnowledgeGapsDashboard />);

    expect(kpi("Open gaps")).toHaveTextContent("6");
    expect(kpi("Unanswered queries")).toHaveTextContent("11");
    expect(kpi("Low-confidence topics")).toHaveTextContent("1");
    expect(
      screen.getByRole("heading", { name: "Add guidance for Expense policy" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("High priority · Address 4 recurring queries"),
    ).toBeInTheDocument();
    expect(screen.getByText("Related: col-1")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Add source" })).toHaveAttribute(
      "href",
      "/documents",
    );

    const rows = dataRows();
    expect(rows[0]).toHaveTextContent("How do I claim?");
    expect(within(rows[0]).getByText("Open")).toHaveClass("bg-rose-100");
    expect(rows[1]).toHaveTextContent("No example query stored");
    expect(within(rows[1]).getByText("In review")).toHaveClass("bg-amber-100");
    await waitForCharts(container, 1);
  });

  it("uses placeholder copy when there are no knowledge gaps", () => {
    render(<KnowledgeGapsDashboard />);

    expect(
      screen.getByRole("heading", {
        name: "Add guidance for the leading gap",
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/^The leading topic is the largest unresolved cluster/),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Related: Unassigned collection"),
    ).toBeInTheDocument();
    expect(kpi("Unanswered queries")).toHaveTextContent("0");
    expect(dataRows()).toHaveLength(0);
  });
});
