import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  EvaluationInsightsRow,
  EvaluationKpiGrid,
  EvaluationRunsFilterBar,
  EvaluationRunsTable,
  EvaluationSetsOverviewTable,
  EvaluationStatusBadge,
  EvaluationsPageHeader,
  RecentRunsPanel,
  RunsTableSkeleton,
  resolveKpiTrendLabel,
} from "@/components/evaluations/evaluation-ui";
import type {
  EvaluationRunListItem,
  EvaluationRunStatus,
  RunFilters,
} from "@/components/evaluations/evaluation-view-model";
import { renderWithProviders } from "@/test/render";

describe("EvaluationStatusBadge", () => {
  it.each([
    ["queued", "Queued", "amber"],
    ["running", "Running", "blue"],
    ["completed", "Completed", "emerald"],
    ["failed", "Failed", "rose"],
    ["cancelled", "Cancelled", "zinc"],
    ["unknown", "Unknown", "slate"],
  ] as const)("renders %s", (status, label, tone) => {
    renderWithProviders(<EvaluationStatusBadge status={status} />);
    expect(screen.getByText(label).className).toContain(tone);
  });
});

describe("EvaluationsPageHeader", () => {
  it("lets run-capable users start runs and create sets", () => {
    const onStartRun = vi.fn();
    const onCreateSet = vi.fn();
    renderWithProviders(
      <EvaluationsPageHeader
        canRun
        canCreateSet
        onStartRun={onStartRun}
        onCreateSet={onCreateSet}
      />,
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Start evaluation run" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "New Set" }));
    expect(onStartRun).toHaveBeenCalledTimes(1);
    expect(onCreateSet).toHaveBeenCalledTimes(1);
    expect(
      screen.getByRole("link", { name: "Pipeline Explorer" }),
    ).toHaveAttribute("href", "/rag-pipeline");
    expect(screen.queryByText(/only owner\/admin/)).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Start evaluation run" }),
    ).not.toHaveAttribute("title");
  });

  it("disables the run button with the given reason", () => {
    renderWithProviders(
      <EvaluationsPageHeader
        canRun={false}
        canCreateSet={false}
        runDisabledReason="No permission"
        onStartRun={vi.fn()}
        onCreateSet={vi.fn()}
      />,
    );
    const start = screen.getByRole("button", { name: "Start evaluation run" });
    expect(start).toBeDisabled();
    expect(start).toHaveAttribute("title", "No permission");
    expect(
      screen.queryByRole("button", { name: "New Set" }),
    ).not.toBeInTheDocument();
    expect(screen.getByText(/only owner\/admin/)).toBeInTheDocument();
  });

  it("falls back to the generic restriction title", () => {
    renderWithProviders(
      <EvaluationsPageHeader
        canRun={false}
        canCreateSet={false}
        onStartRun={vi.fn()}
        onCreateSet={vi.fn()}
      />,
    );
    expect(
      screen.getByRole("button", { name: "Start evaluation run" }),
    ).toHaveAttribute("title", "This action is restricted.");
  });
});

describe("EvaluationKpiGrid", () => {
  it("renders every tone, sparkline and the unavailable note", () => {
    const { container } = renderWithProviders(
      <EvaluationKpiGrid
        items={[
          {
            id: "a",
            label: "Alpha",
            value: "90%",
            helper: "helper-a",
            tone: "good",
            trendTone: "good",
            trendLabel: "+1.0%",
            sparkline: "drop",
          },
          {
            id: "b",
            label: "Beta",
            value: "N/A",
            helper: "helper-b",
            tone: "warn",
            trendTone: "warn",
            sparkline: "flat",
            unavailable: true,
          },
          {
            id: "c",
            label: "Gamma",
            value: "1",
            helper: "helper-c",
            tone: "bad",
            trendTone: "bad",
            sparkline: "wave",
          },
          {
            id: "d",
            label: "Delta",
            value: "2",
            helper: "helper-d",
          },
        ]}
      />,
    );
    expect(screen.getByText("+1.0%")).toBeInTheDocument();
    // helper is shown when there is no trend label
    expect(screen.getByText("helper-b")).toBeInTheDocument();
    expect(screen.getByText("helper-d").className).toContain("gray-100");
    expect(
      screen.getAllByText(
        "This metric is unavailable in the current response.",
      ),
    ).toHaveLength(1);
    const paths = Array.from(container.querySelectorAll("path")).map((p) =>
      p.getAttribute("d"),
    );
    expect(new Set(paths).size).toBe(4);
  });
});

describe("EvaluationSetsOverviewTable", () => {
  it("shows the empty state without rows", () => {
    renderWithProviders(
      <EvaluationSetsOverviewTable
        rows={[]}
        selectedSetId={null}
        canCreateSet
        onSelectSet={vi.fn()}
        onCreateSet={vi.fn()}
      />,
    );
    expect(screen.getByText("No evaluation sets yet")).toBeInTheDocument();
  });

  it("renders rows with score bars and wires select and create", () => {
    const onSelectSet = vi.fn();
    const onCreateSet = vi.fn();
    renderWithProviders(
      <EvaluationSetsOverviewTable
        rows={[
          {
            setId: "s1",
            name: "High",
            author: "ann@example.com",
            questionCount: 12,
            latencyMs: 412.6,
            score: 0.9,
            statusLabel: "Stable",
            statusTone: "good",
          },
          {
            setId: "s2",
            name: "Mid",
            author: "bob",
            questionCount: 1,
            latencyMs: null,
            score: 55,
            statusLabel: "Degraded",
            statusTone: "warn",
          },
          {
            setId: "s3",
            name: "Low",
            author: "cy",
            questionCount: 0,
            latencyMs: Number.NaN,
            score: null,
            statusLabel: "Critical",
            statusTone: "bad",
          },
          {
            setId: "s4",
            name: "None",
            author: "di",
            questionCount: 0,
            latencyMs: null,
            score: Number.NaN,
            statusLabel: "No Data",
            statusTone: "muted",
          },
        ]}
        selectedSetId="s2"
        canCreateSet={false}
        onSelectSet={onSelectSet}
        onCreateSet={onCreateSet}
      />,
    );
    expect(screen.getByText("413ms")).toBeInTheDocument();
    expect(screen.getAllByText("N/A").length).toBeGreaterThan(2);
    expect(screen.getByText("Stable").className).toContain("emerald");
    expect(screen.getByText("Degraded").className).toContain("amber");
    expect(screen.getByText("Critical").className).toContain("rose");
    expect(screen.getByText("No Data").className).toContain("slate");
    expect(screen.getByText("Mid").closest("tr")?.className).toContain(
      "indigo",
    );
    expect(
      screen.queryByRole("button", { name: "New Set" }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "High" }));
    expect(onSelectSet).toHaveBeenCalledWith("s1");
    expect(onCreateSet).not.toHaveBeenCalled();
  });

  it("offers a New Set button for creators", () => {
    const onCreateSet = vi.fn();
    renderWithProviders(
      <EvaluationSetsOverviewTable
        rows={[
          {
            setId: "s1",
            name: "One",
            author: "a",
            questionCount: 1,
            latencyMs: 1,
            score: 0.5,
            statusLabel: "x",
            statusTone: "muted",
          },
        ]}
        selectedSetId={null}
        canCreateSet
        onSelectSet={vi.fn()}
        onCreateSet={onCreateSet}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "New Set" }));
    expect(onCreateSet).toHaveBeenCalledTimes(1);
  });
});

describe("RecentRunsPanel", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-06-10T12:00:00Z"));
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("shows the empty state", () => {
    renderWithProviders(
      <RecentRunsPanel items={[]} activeRunId={null} onSelectRun={vi.fn()} />,
    );
    expect(screen.getByText("No recent evaluation runs")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View all runs" })).toHaveAttribute(
      "href",
      "#evaluation-inspector",
    );
  });

  it("renders status glyphs, relative times and labels", () => {
    const onSelectRun = vi.fn();
    const mk = (
      id: string,
      status: EvaluationRunStatus,
      createdAt: string,
      extra: Partial<{
        modelLabel: string | null;
        rerankerLabel: string | null;
        durationMs: number | null;
      }> = {},
    ) => ({
      runId: id,
      runName: `Run ${id}`,
      status,
      createdAt,
      durationMs: 65_000,
      modelLabel: null,
      rerankerLabel: null,
      ...extra,
    });
    renderWithProviders(
      <RecentRunsPanel
        items={[
          mk("now", "running", "2026-06-10T11:59:50Z", {
            modelLabel: "GPT",
            rerankerLabel: "Rerank",
          }),
          mk("mins", "queued", "2026-06-10T11:30:00Z"),
          mk("hours", "completed", "2026-06-10T09:00:00Z"),
          mk("days", "failed", "2026-06-07T12:00:00Z", { durationMs: null }),
          mk("bad", "cancelled", "not-a-date"),
          mk("future", "unknown", "2026-06-11T12:00:00Z"),
        ]}
        activeRunId="mins"
        onSelectRun={onSelectRun}
      />,
    );
    expect(screen.getAllByText("just now")).toHaveLength(2);
    expect(screen.getByText("30m ago")).toBeInTheDocument();
    expect(screen.getByText("3h ago")).toBeInTheDocument();
    expect(screen.getByText("3d ago")).toBeInTheDocument();
    expect(screen.getByText("Unknown")).toBeInTheDocument();
    expect(screen.getByText("GPT")).toBeInTheDocument();
    expect(screen.getByText("Rerank")).toBeInTheDocument();
    expect(screen.getAllByText("▶")).toHaveLength(2);
    expect(screen.getByText("✓")).toBeInTheDocument();
    expect(screen.getByText("!")).toBeInTheDocument();
    expect(screen.getAllByText("○").length).toBe(2);
    const active = screen.getByText("Run mins").closest("button");
    expect(active?.className).toContain("indigo-50");
    fireEvent.click(screen.getByText("Run hours"));
    expect(onSelectRun).toHaveBeenCalledWith("hours");
  });
});

describe("EvaluationInsightsRow", () => {
  function row(overrides: Record<string, unknown> = {}) {
    return {
      retrievalP95Ms: null,
      generationP95Ms: null,
      hallucinationRisk: null,
      hallucinationRiskDelta: null,
      nextRunLabel: "Baseline",
      nextRunEta: "03:00:00",
      onTriggerRun: vi.fn(),
      triggerDisabled: false,
      ...overrides,
    };
  }

  it("shows N/A placeholders and wires the trigger buttons", () => {
    const props = row();
    renderWithProviders(<EvaluationInsightsRow {...props} />);
    expect(screen.getAllByText("N/A")).toHaveLength(3);
    expect(screen.getByText("No prior delta")).toBeInTheDocument();
    expect(screen.getByText("03:00:00")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Trigger manually" }));
    fireEvent.click(
      screen.getByRole("button", { name: "Start an evaluation run" }),
    );
    expect(props.onTriggerRun).toHaveBeenCalledTimes(2);
  });

  it("renders latencies, clamped risk and a decrease delta", () => {
    renderWithProviders(
      <EvaluationInsightsRow
        {...row({
          retrievalP95Ms: 240.4,
          generationP95Ms: 4000,
          hallucinationRisk: 1.7,
          hallucinationRiskDelta: -0.05,
          triggerDisabled: true,
        })}
      />,
    );
    expect(screen.getByText("240ms")).toBeInTheDocument();
    expect(screen.getByText("4000ms")).toBeInTheDocument();
    expect(screen.getByText("100%")).toBeInTheDocument();
    expect(screen.getByText("Decrease 5.0%")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Trigger manually" }),
    ).toBeDisabled();
  });

  it("renders an increase delta and tiny latencies with a minimum width", () => {
    const { container } = renderWithProviders(
      <EvaluationInsightsRow
        {...row({
          retrievalP95Ms: 5,
          generationP95Ms: 5,
          hallucinationRisk: -0.2,
          hallucinationRiskDelta: 0.1,
        })}
      />,
    );
    expect(screen.getByText("Increase 10.0%")).toBeInTheDocument();
    expect(screen.getByText("0%")).toBeInTheDocument();
    const bars = container.querySelectorAll<HTMLElement>(".h-full");
    expect(bars[0].style.width).toBe("8%");
    expect(bars[1].style.width).toBe("8%");
  });

  it("treats a non-finite risk as unavailable", () => {
    renderWithProviders(
      <EvaluationInsightsRow {...row({ hallucinationRisk: Number.NaN })} />,
    );
    expect(screen.getAllByText("N/A").length).toBeGreaterThan(0);
  });
});

describe("EvaluationRunsFilterBar", () => {
  const filters: RunFilters = {
    query: "",
    status: "all",
    datasetId: "all",
    owner: "all",
    dateFrom: "",
    dateTo: "",
    sortBy: "created_desc",
  };

  it("emits a merged filter object for every control and resets", () => {
    const onChange = vi.fn();
    const onReset = vi.fn();
    renderWithProviders(
      <EvaluationRunsFilterBar
        filters={filters}
        datasetOptions={[{ id: "d1", name: "Dataset One" }]}
        ownerOptions={["ann@example.com", "unavailable"]}
        onChange={onChange}
        onReset={onReset}
      />,
    );
    fireEvent.change(screen.getByLabelText("Search runs"), {
      target: { value: "smoke" },
    });
    expect(onChange).toHaveBeenLastCalledWith({ ...filters, query: "smoke" });
    fireEvent.change(screen.getByLabelText("Status"), {
      target: { value: "failed" },
    });
    expect(onChange).toHaveBeenLastCalledWith({ ...filters, status: "failed" });
    fireEvent.change(screen.getByLabelText("Dataset"), {
      target: { value: "d1" },
    });
    expect(onChange).toHaveBeenLastCalledWith({ ...filters, datasetId: "d1" });
    fireEvent.change(screen.getByLabelText("Owner"), {
      target: { value: "ann@example.com" },
    });
    expect(onChange).toHaveBeenLastCalledWith({
      ...filters,
      owner: "ann@example.com",
    });
    fireEvent.change(screen.getByLabelText("From"), {
      target: { value: "2026-06-01" },
    });
    expect(onChange).toHaveBeenLastCalledWith({
      ...filters,
      dateFrom: "2026-06-01",
    });
    fireEvent.change(screen.getByLabelText("To"), {
      target: { value: "2026-06-30" },
    });
    expect(onChange).toHaveBeenLastCalledWith({
      ...filters,
      dateTo: "2026-06-30",
    });
    fireEvent.change(screen.getByLabelText("Sort runs"), {
      target: { value: "score_desc" },
    });
    expect(onChange).toHaveBeenLastCalledWith({
      ...filters,
      sortBy: "score_desc",
    });
    expect(screen.getByRole("option", { name: "Unavailable" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Reset filters" }));
    expect(onReset).toHaveBeenCalledTimes(1);
  });
});

function run(
  id: string,
  overrides: Partial<EvaluationRunListItem> = {},
): EvaluationRunListItem {
  return {
    runId: id,
    runName: `Run ${id}`,
    datasetId: "d1",
    datasetName: "Dataset One",
    status: "completed",
    statusLabel: "Completed",
    score: 0.8,
    regressions: 2,
    startedBy: "ann@example.com",
    passRate: null,
    citationAccuracy: null,
    retrievalHitRate: null,
    latencyMsAverage: null,
    costUsdTotal: null,
    durationMs: 61_000,
    startedAt: null,
    completedAt: null,
    createdAt: "2026-06-01T10:00:00Z",
    updatedAt: "2026-06-01T10:00:00Z",
    isComparisonAvailable: false,
    source: "live",
    ...overrides,
  } as EvaluationRunListItem;
}

describe("EvaluationRunsTable", () => {
  it("shows the no-match empty state", () => {
    renderWithProviders(
      <EvaluationRunsTable
        runs={[]}
        activeRunId={null}
        onSelectRun={vi.fn()}
      />,
    );
    expect(screen.getByText("No runs match these filters")).toBeInTheDocument();
  });

  it("renders rows without a compare column and selects a run", () => {
    const onSelectRun = vi.fn();
    renderWithProviders(
      <EvaluationRunsTable
        runs={[
          run("a"),
          run("b", { regressions: null, startedBy: null, score: null }),
        ]}
        activeRunId="a"
        onSelectRun={onSelectRun}
      />,
    );
    expect(
      screen.queryByRole("columnheader", { name: "Compare" }),
    ).not.toBeInTheDocument();
    expect(screen.getAllByText("Unavailable")).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: /Run b/ }));
    expect(onSelectRun).toHaveBeenCalledWith("b");
  });

  it("renders the compare column states", () => {
    const onCompareWith = vi.fn();
    renderWithProviders(
      <EvaluationRunsTable
        runs={[run("a"), run("b"), run("c")]}
        activeRunId="a"
        compareRunId="b"
        onSelectRun={vi.fn()}
        onCompareWith={onCompareWith}
      />,
    );
    expect(screen.getByText("Active")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Comparing" })).toBeVisible();
    const rowB = screen.getByRole("button", { name: /Run b/ }).closest("tr");
    expect(rowB?.className).toContain("amber");
    const rowC = screen.getByRole("button", { name: /Run c/ }).closest("tr");
    fireEvent.click(
      within(rowC as HTMLElement).getByRole("button", { name: "Compare" }),
    );
    expect(onCompareWith).toHaveBeenCalledWith("c");
  });
});

describe("misc helpers", () => {
  it("renders the skeleton placeholders", () => {
    const { container } = renderWithProviders(<RunsTableSkeleton />);
    expect(container.querySelectorAll(".animate-pulse")).toHaveLength(5);
  });

  it("formats KPI trend labels", () => {
    expect(resolveKpiTrendLabel(null)).toBe("Stable");
    expect(resolveKpiTrendLabel(undefined)).toBe("Stable");
    expect(resolveKpiTrendLabel(Number.NaN)).toBe("Stable");
    expect(resolveKpiTrendLabel(0.052)).toBe("+5.2%");
    expect(resolveKpiTrendLabel(-0.1)).toBe("-10.0%");
    expect(resolveKpiTrendLabel(0)).toBe("Stable");
  });
});
