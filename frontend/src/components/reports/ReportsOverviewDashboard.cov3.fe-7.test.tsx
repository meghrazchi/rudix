import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ReportsOverviewDashboard } from "@/components/reports/ReportsOverviewDashboard";
import { DEFAULT_REPORT_FILTERS } from "@/lib/reports";

const mocks = vi.hoisted(() => ({
  getReportsOverview: vi.fn(),
  filters: {} as Record<string, string>,
}));

vi.mock("@/lib/reports-overview", async (importOriginal) => {
  const original =
    await importOriginal<typeof import("@/lib/reports-overview")>();
  return { ...original, getReportsOverview: mocks.getReportsOverview };
});

vi.mock("@/components/reports/ReportFilters", () => ({
  useReportFilters: () => ({ filters: mocks.filters }),
}));

const emptyData = {
  usage: null,
  analytics: null,
  trends: null,
  trust: null,
  failedJobs: null,
  conflicts: null,
  gaps: null,
  feedbackMetrics: null,
  feedbackItems: null,
  connectors: null,
  answerQuality: null,
  unavailable: [] as string[],
};

function renderDashboard() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <ReportsOverviewDashboard />
    </QueryClientProvider>,
  );
}

describe("ReportsOverviewDashboard states", () => {
  beforeEach(() => {
    mocks.filters = { ...DEFAULT_REPORT_FILTERS };
    mocks.getReportsOverview.mockReset();
    mocks.getReportsOverview.mockResolvedValue(emptyData);
  });

  it("shows a loading state while the overview is pending", () => {
    mocks.getReportsOverview.mockReturnValue(new Promise(() => {}));
    renderDashboard();

    expect(screen.getByRole("status")).toHaveTextContent(
      "Loading reports overview",
    );
  });

  it("offers a retry after a failed load", async () => {
    mocks.getReportsOverview.mockRejectedValueOnce(new Error("boom"));
    renderDashboard();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Reports overview unavailable",
    );
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(
      await screen.findByRole("heading", { name: "Overview" }),
    ).toBeInTheDocument();
    expect(mocks.getReportsOverview).toHaveBeenCalledTimes(2);
  });

  it("guides an empty workspace with unfiltered links and no actions", async () => {
    mocks.getReportsOverview.mockResolvedValue({
      ...emptyData,
      unavailable: ["usage", "trust"],
    });
    renderDashboard();

    expect(
      await screen.findByText("Build your first workspace report"),
    ).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "usage, trust data is temporarily unavailable.",
    );
    expect(
      screen.getByRole("link", { name: "Upload sources" }),
    ).toHaveAttribute("href", "/documents");
    expect(
      screen.getByRole("link", { name: "Ask a question" }),
    ).toHaveAttribute("href", "/chat");
    expect(
      screen.getByRole("link", { name: "Open Questions asked report" }),
    ).toHaveAttribute("href", "/reports/usage-adoption");
    expect(screen.getAllByText("No activity in this period")).toHaveLength(8);
    expect(screen.getByText("All clear")).toHaveClass("bg-emerald-100");
    expect(screen.getByText("No urgent actions")).toBeInTheDocument();
  });

  it("is not empty when documents exist without questions", async () => {
    mocks.getReportsOverview.mockResolvedValue({
      ...emptyData,
      usage: {
        totals: { questions_asked: 0, active_users: 0, documents: 2 },
        series: [],
      },
    });
    renderDashboard();

    await screen.findByRole("heading", { name: "Overview" });
    expect(
      screen.queryByText("Build your first workspace report"),
    ).not.toBeInTheDocument();
  });

  it("limits connector health to the selected connector", async () => {
    mocks.filters = { ...DEFAULT_REPORT_FILTERS, connector: "connector-2" };
    mocks.getReportsOverview.mockResolvedValue({
      ...emptyData,
      connectors: {
        total: 2,
        items: [
          { id: "connector-1", status: "active", error_message: null },
          { id: "connector-2", status: "active", error_message: "Expired" },
        ],
      },
    });
    renderDashboard();

    // An active connector that carries an error message counts as failed.
    expect(
      await screen.findByRole("img", { name: "Healthy: 0, Failed: 1" }),
    ).toBeInTheDocument();
  });
});
