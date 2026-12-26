import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentProps } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { EvaluationsPage } from "@/components/evaluations/EvaluationsPage";
import type {
  EvaluationInsightsRow,
  EvaluationKpiGrid,
  EvaluationRunsFilterBar,
  EvaluationRunsTable,
  EvaluationSetsOverviewTable,
  RecentRunsPanel,
} from "@/components/evaluations/evaluation-ui";
import type { EvaluationRunHistoryRecord } from "@/components/evaluations/evaluation-view-model";
import type { RunComparisonPanel } from "@/components/evaluations/run-comparison";
import type { EvaluationRunDetailSection } from "@/components/evaluations/evaluation-run-detail";
import { ApiClientError } from "@/lib/api/errors";
import type {
  EvaluationRunDetailResponse,
  EvaluationSetListResponse,
} from "@/lib/api/evaluations";
import { renderWithProviders } from "@/test/render";

// The page is the unit under test: children are replaced by stubs that record
// their props, so derived values and callbacks can be checked directly.
type Captured = {
  kpis: ComponentProps<typeof EvaluationKpiGrid>;
  overview: ComponentProps<typeof EvaluationSetsOverviewTable>;
  recent: ComponentProps<typeof RecentRunsPanel>;
  insights: ComponentProps<typeof EvaluationInsightsRow>;
  filters: ComponentProps<typeof EvaluationRunsFilterBar>;
  runs: ComponentProps<typeof EvaluationRunsTable>;
  detail: ComponentProps<typeof EvaluationRunDetailSection>;
  comparison: ComponentProps<typeof RunComparisonPanel>;
};

const captured = vi.hoisted(() => ({}) as Record<string, unknown>);
const push = vi.hoisted(() => vi.fn());
const api = vi.hoisted(() => ({
  listEvaluationSets: vi.fn(),
  listEvaluationQuestions: vi.fn(),
  getEvaluationRun: vi.fn(),
}));

function props<K extends keyof Captured>(key: K): Captured[K] {
  return captured[key] as Captured[K];
}

const history = vi.hoisted(() => ({ rows: [] as never[] }));
vi.mock("@/components/evaluations/use-run-history", () => ({
  useRunHistory: () => history.rows,
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push }),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "unauthenticated", session: null },
  }),
}));

vi.mock("@/components/evaluations/evaluation-ui", async (importOriginal) => {
  const actual =
    await importOriginal<
      typeof import("@/components/evaluations/evaluation-ui")
    >();
  const record = (key: string) => (input: unknown) => {
    captured[key] = input;
    return null;
  };
  return {
    ...actual,
    EvaluationsPageHeader: () => null,
    EvaluationKpiGrid: record("kpis"),
    EvaluationSetsOverviewTable: record("overview"),
    RecentRunsPanel: record("recent"),
    EvaluationInsightsRow: record("insights"),
    EvaluationRunsFilterBar: record("filters"),
    EvaluationRunsTable: record("runs"),
    RunsTableSkeleton: () => null,
  };
});

vi.mock("@/components/evaluations/evaluation-run-detail", () => ({
  EvaluationRunDetailSection: (input: unknown) => {
    captured.detail = input;
    return <div data-testid="run-detail" />;
  },
  EvaluationCasesSection: () => null,
  EvaluationRunDetailSkeleton: () => null,
}));

vi.mock("@/components/evaluations/run-comparison", () => ({
  RunComparisonPanel: (input: unknown) => {
    captured.comparison = input;
    return <div data-testid="comparison" />;
  },
}));

vi.mock("@/components/evaluations/evaluation-sets-section", () => ({
  EvaluationSetsSection: () => null,
}));
vi.mock("@/components/evaluations/dataset-builder", () => ({
  DatasetBuilderPanel: () => null,
}));
vi.mock("@/components/evaluations/evaluation-dialogs", () => ({
  CreateEvaluationSetDialog: () => null,
  StartEvaluationRunDialog: () => null,
}));
vi.mock("@/components/onboarding/OnboardingCtaBanner", () => ({
  OnboardingCtaBanner: () => null,
}));

vi.mock("@/lib/api/evaluations", () => ({
  listEvaluationSets: () => api.listEvaluationSets(),
  listEvaluationQuestions: () => api.listEvaluationQuestions(),
  getEvaluationRun: (id: string, params: unknown) =>
    api.getEvaluationRun(id, params),
  createEvaluationQuestion: vi.fn(),
  createEvaluationSet: vi.fn(),
  runEvaluation: vi.fn(),
}));
vi.mock("@/lib/api/documents", () => ({
  listDocuments: () => new Promise(() => undefined),
}));
vi.mock("@/lib/api/chunking-profiles", () => ({
  listChunkingProfiles: () => new Promise(() => undefined),
}));
vi.mock("@/lib/api/model-profiles", () => ({
  listModelProfiles: () => new Promise(() => undefined),
}));

function setList(ids: string[]): EvaluationSetListResponse {
  return {
    items: ids.map((id) => ({
      evaluation_set_id: id,
      name: `Name ${id}`,
      description: null,
      question_count: 1,
      status: "active",
      version: 1,
      scope: {},
      created_at: "2026-05-16T10:00:00Z",
      updated_at: "2026-05-16T10:00:00Z",
    })),
    total: ids.length,
    limit: 100,
    offset: 0,
  };
}

function historyRow(
  runId: string,
  datasetId: string,
  overrides: Partial<EvaluationRunHistoryRecord> = {},
): EvaluationRunHistoryRecord {
  return {
    runId,
    runName: runId,
    datasetId,
    datasetName: datasetId,
    status: "completed",
    score: null,
    regressions: null,
    startedBy: null,
    passRate: null,
    citationAccuracy: null,
    retrievalHitRate: null,
    latencyMsAverage: null,
    costUsdTotal: null,
    durationMs: null,
    startedAt: null,
    completedAt: null,
    createdAt: "2026-05-16T10:00:00Z",
    updatedAt: "2026-05-16T10:00:00Z",
    isComparisonAvailable: false,
    ...overrides,
  };
}

function seedHistory(rows: EvaluationRunHistoryRecord[]): void {
  history.rows = rows as never[];
}

function runDetail(
  overrides: Partial<EvaluationRunDetailResponse> = {},
): EvaluationRunDetailResponse {
  return {
    evaluation_run_id: "run-1",
    evaluation_set_id: "set-1",
    status: "completed",
    engine: "v1",
    config: {},
    summary: {},
    failure_reason: null,
    failure_type: null,
    started_at: null,
    completed_at: null,
    created_at: "2026-05-16T10:00:00Z",
    updated_at: "2026-05-16T10:00:00Z",
    results: { items: [], total: 0, limit: 20, offset: 0 },
    ...overrides,
  };
}

function apiError(status: number, userMessage: string): ApiClientError {
  return new ApiClientError({
    status,
    code: "failed",
    message: userMessage,
    details: null,
    requestId: null,
    userMessage,
    actionMessage: null,
    retryable: false,
  });
}

const kpi = (id: string) => props("kpis").items.find((item) => item.id === id)!;

beforeEach(() => {
  localStorage.clear();
  history.rows = [];
  push.mockReset();
  Object.keys(captured).forEach((key) => delete captured[key]);
  Object.values(api).forEach((fn) => fn.mockReset());
  api.listEvaluationSets.mockResolvedValue(setList(["set-1", "set-2"]));
  api.listEvaluationQuestions.mockResolvedValue({ items: [], total: 0 });
  api.getEvaluationRun.mockReturnValue(new Promise(() => undefined));
});

describe("EvaluationsPage set overview", () => {
  it("derives a status label and tone from each set's latest run", async () => {
    const cases = [
      ["queued", { status: "queued" as const }, "Queued", "muted"],
      ["running", { status: "running" as const }, "Running", "muted"],
      ["failed", { status: "failed" as const }, "Critical", "muted"],
      ["stable", { score: 0.9 }, "Stable", "good"],
      ["degraded", { score: 75 }, "Degraded", "warn"],
      ["critical", { score: 0.2 }, "Critical", "bad"],
      ["unscored", {}, "Completed", "muted"],
    ] as const;
    api.listEvaluationSets.mockResolvedValue(
      setList([...cases.map(([id]) => id), "never-run"]),
    );
    seedHistory(
      cases.map(([id, overrides]) => historyRow(`run-${id}`, id, overrides)),
    );
    renderWithProviders(<EvaluationsPage />);

    await waitFor(() => expect(props("overview").rows).toHaveLength(8));
    for (const [id, , statusLabel, statusTone] of cases) {
      expect(
        props("overview").rows.find((row) => row.setId === id),
      ).toMatchObject({ statusLabel, statusTone, author: "Unavailable" });
    }
    expect(props("overview").rows.at(-1)).toMatchObject({
      statusLabel: "No Data",
      score: null,
    });
    expect(props("filters").ownerOptions).toEqual(["unavailable"]);
  });

  it.each([
    {
      current: [0.9, 0.5, 0.6],
      previous: [0.6, 0.8, 0.6],
      tones: ["good", "bad", "muted"],
      sparklines: ["rise", "rise"],
    },
    {
      current: [0.5, 0.7, 0.9],
      previous: [0.8, 0.7, 0.4],
      tones: ["bad", "muted", "good"],
      sparklines: ["drop", "rise"],
    },
    {
      current: [0.7, 0.9, 0.4],
      previous: [0.7, 0.6, 0.8],
      tones: ["muted", "good", "bad"],
      sparklines: ["rise", "drop"],
    },
  ])(
    "compares the latest run $current with the previous one $previous",
    async ({ current, previous, tones, sparklines }) => {
      seedHistory([
        historyRow("run-old", "set-1", {
          retrievalHitRate: previous[0]!,
          citationAccuracy: previous[1]!,
          passRate: previous[2]!,
          updatedAt: "",
          createdAt: "2026-05-01T10:00:00Z",
        }),
        historyRow("run-new", "set-1", {
          retrievalHitRate: current[0]!,
          citationAccuracy: current[1]!,
          passRate: current[2]!,
        }),
      ]);
      renderWithProviders(<EvaluationsPage />);

      await waitFor(() => expect(props("recent").activeRunId).toBe("run-new"));
      expect(props("recent").items.map((item) => item.runId)).toEqual([
        "run-new",
        "run-old",
      ]);
      expect(kpi("retrieval-hit-rate").value).toBe(
        `${(current[0]! * 100).toFixed(1)}%`,
      );
      expect([
        kpi("retrieval-hit-rate").trendTone,
        kpi("citation-accuracy").trendTone,
        kpi("pass-rate").trendTone,
      ]).toEqual(tones);
      expect([
        kpi("retrieval-hit-rate").sparkline,
        kpi("pass-rate").sparkline,
      ]).toEqual(sparklines);
    },
  );

  it("parses string metrics and names an unknown dataset by its id", async () => {
    api.getEvaluationRun.mockResolvedValue(
      runDetail({
        evaluation_set_id: "set-removed",
        status: "queued",
        summary: { faithfulness_score: "80", hallucination_rate: "n/a" },
      }),
    );
    renderWithProviders(<EvaluationsPage initialRunId="run-1" />);

    await screen.findByTestId("run-detail");
    expect(kpi("faithfulness").value).toBe("80.0%");
    expect(props("insights").hallucinationRisk).toBeNull();
    expect(props("insights").nextRunEta).toMatch(/^\d{2}:\d{2}:\d{2}$/);
    expect(props("detail").datasetName).toBe("set-removed");
  });
});

describe("EvaluationsPage navigation", () => {
  it("selects sets and runs, and resets the run filters", async () => {
    seedHistory([
      historyRow("run-a", "set-1"),
      historyRow("run-b", "set-2", { startedBy: "ada" }),
    ]);
    renderWithProviders(<EvaluationsPage />);
    await waitFor(() => expect(props("runs").activeRunId).toBe("run-a"));

    act(() => props("overview").onSelectSet("set-2"));
    expect(props("overview").selectedSetId).toBe("set-2");
    expect(props("runs").activeRunId).toBe("run-b");
    expect(props("insights").nextRunLabel).toBe("Name set-2 Baseline");

    act(() => props("recent").onSelectRun("run a/1"));
    expect(push).toHaveBeenLastCalledWith("/evaluations/runs/run%20a%2F1");
    act(() => props("runs").onSelectRun("run-a"));
    expect(push).toHaveBeenLastCalledWith("/evaluations/runs/run-a");
    expect(props("runs").activeRunId).toBe("run-a");

    const defaults = props("filters").filters;
    act(() => props("filters").onChange({ ...defaults, owner: "ada" }));
    expect(props("runs").runs.map((run) => run.runId)).toEqual(["run-b"]);
    act(() => props("filters").onReset());
    expect(props("filters").filters).toEqual(defaults);
    expect(props("runs").runs).toHaveLength(2);
  });

  it("switches between run detail and comparison, and pages results", async () => {
    seedHistory([historyRow("run-0", "set-1")]);
    api.getEvaluationRun.mockResolvedValue(
      runDetail({ results: { items: [], total: 45, limit: 20, offset: 0 } }),
    );
    renderWithProviders(<EvaluationsPage initialRunId="run-1" />);
    await screen.findByTestId("run-detail");

    // comparing the active run with itself is ignored
    act(() => props("runs").onCompareWith!("run-1"));
    expect(screen.queryByTestId("comparison")).not.toBeInTheDocument();

    act(() => props("runs").onCompareWith!("run-0"));
    expect(screen.getByTestId("comparison")).toBeInTheDocument();
    expect(props("comparison")).toMatchObject({
      runAId: "run-1",
      runBId: "run-0",
    });
    await userEvent.click(
      screen.getByRole("button", { name: "Comparison view" }),
    );
    expect(screen.getByTestId("comparison")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Run detail" }));
    expect(screen.getByTestId("run-detail")).toBeInTheDocument();

    act(() => props("runs").onCompareWith!("run-0"));
    act(() => props("comparison").onClose!());
    expect(screen.queryByTestId("comparison")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(api.getEvaluationRun).toHaveBeenLastCalledWith("run-1", {
        limit: 20,
        offset: 20,
      }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Previous" }),
    );
    expect(
      await screen.findByRole("button", { name: "Previous" }),
    ).toBeDisabled();
  });
});

describe("EvaluationsPage error states", () => {
  it.each([
    [403, "Run detail is restricted"],
    [404, "Run not found or inaccessible"],
  ])("explains a %s from the run detail", async (status, title) => {
    api.getEvaluationRun.mockRejectedValue(apiError(status, "Nope."));
    renderWithProviders(<EvaluationsPage initialRunId="run-1" />);

    expect(await screen.findByText(title)).toBeInTheDocument();
  });

  it("retries a failed run detail request", async () => {
    api.getEvaluationRun
      .mockRejectedValueOnce(apiError(500, "Run store is down."))
      .mockResolvedValue(runDetail());
    renderWithProviders(<EvaluationsPage initialRunId="run-1" />);
    expect(await screen.findByText("Run store is down.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByTestId("run-detail")).toBeInTheDocument();
  });

  it("restricts the page when the questions are forbidden", async () => {
    api.listEvaluationQuestions.mockRejectedValue(apiError(403, "No."));
    renderWithProviders(<EvaluationsPage />);

    expect(
      await screen.findByText("Evaluation access is restricted"),
    ).toBeInTheDocument();
  });

  it("offers a retry when the evaluation backend is unavailable", async () => {
    api.listEvaluationSets.mockRejectedValue(apiError(503, "Down."));
    renderWithProviders(<EvaluationsPage />);
    expect(
      await screen.findByText("Evaluation backend is currently unavailable"),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() =>
      expect(api.listEvaluationSets).toHaveBeenCalledTimes(2),
    );
  });

  it("retries from both panels after a list failure", async () => {
    api.listEvaluationSets.mockRejectedValue(apiError(500, "Sets failed."));
    renderWithProviders(<EvaluationsPage />);

    for (const [index, calls] of [
      [0, 2],
      [1, 3],
    ] as const) {
      await waitFor(() =>
        expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(
          2,
        ),
      );
      await userEvent.click(
        screen.getAllByRole("button", { name: "Retry" })[index]!,
      );
      await waitFor(() =>
        expect(api.listEvaluationSets).toHaveBeenCalledTimes(calls),
      );
    }
  });
});
