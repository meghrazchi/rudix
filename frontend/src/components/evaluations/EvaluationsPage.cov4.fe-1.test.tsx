import { act, screen, waitFor } from "@testing-library/react";
import type { ComponentProps } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { EvaluationsPage } from "@/components/evaluations/EvaluationsPage";
import type {
  EvaluationKpiGrid,
  EvaluationSetsOverviewTable,
  RecentRunsPanel,
} from "@/components/evaluations/evaluation-ui";
import type { EvaluationSetsSection } from "@/components/evaluations/evaluation-sets-section";
import type { EvaluationRunHistoryRecord } from "@/components/evaluations/evaluation-view-model";
import type { EvaluationSetListResponse } from "@/lib/api/evaluations";
import { renderWithProviders } from "@/test/render";

type Captured = {
  kpis: ComponentProps<typeof EvaluationKpiGrid>;
  overview: ComponentProps<typeof EvaluationSetsOverviewTable>;
  recent: ComponentProps<typeof RecentRunsPanel>;
  sets: ComponentProps<typeof EvaluationSetsSection>;
};

const captured = vi.hoisted(() => ({}) as Record<string, unknown>);
const api = vi.hoisted(() => ({
  listEvaluationSets: vi.fn(),
  listEvaluationQuestions: vi.fn(),
  createEvaluationQuestion: vi.fn(),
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
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "owner" } },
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
    EvaluationInsightsRow: () => null,
    EvaluationRunsFilterBar: () => null,
    EvaluationRunsTable: () => null,
    RunsTableSkeleton: () => null,
  };
});
vi.mock("@/components/evaluations/evaluation-run-detail", () => ({
  EvaluationRunDetailSection: () => <div data-testid="run-detail" />,
  EvaluationCasesSection: () => null,
  EvaluationRunDetailSkeleton: () => <div data-testid="run-skeleton" />,
}));
vi.mock("@/components/evaluations/evaluation-sets-section", () => ({
  EvaluationSetsSection: (input: unknown) => {
    captured.sets = input;
    return null;
  },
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
  createEvaluationQuestion: (setId: string, input: unknown) =>
    api.createEvaluationQuestion(setId, input),
  getEvaluationRun: (id: string) => api.getEvaluationRun(id),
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

// History rows come from localStorage, so their values are not guaranteed to
// match the declared types.
function seedHistory(rows: Array<Record<string, unknown>>): void {
  const base: Omit<EvaluationRunHistoryRecord, "runId" | "datasetId"> = {
    runName: "run",
    datasetName: "set",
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
  };
  history.rows = rows.map((row) => ({ ...base, ...row })) as never[];
}

const kpiValue = (id: string) =>
  props("kpis").items.find((item) => item.id === id)!.value;

beforeEach(() => {
  localStorage.clear();
  history.rows = [];
  Object.keys(captured).forEach((key) => delete captured[key]);
  Object.values(api).forEach((fn) => fn.mockReset());
  api.listEvaluationSets.mockResolvedValue(setList(["set-1", "set-2"]));
  api.listEvaluationQuestions.mockResolvedValue({ items: [], total: 0 });
  api.getEvaluationRun.mockReturnValue(new Promise(() => undefined));
});

describe("EvaluationsPage malformed run history", () => {
  it("keeps the stored status and shows zero rates for unusable numbers", async () => {
    seedHistory([
      {
        runId: "run-bad",
        datasetId: "set-1",
        score: "n/a",
        retrievalHitRate: "bad",
        citationAccuracy: "bad",
        passRate: "bad",
      },
    ]);
    renderWithProviders(<EvaluationsPage />);

    await waitFor(() => expect(props("overview").rows).toHaveLength(2));
    expect(props("overview").rows[0]).toMatchObject({
      statusLabel: "Completed",
      statusTone: "muted",
    });
    expect(kpiValue("retrieval-hit-rate")).toBe("0.0%");
    expect(kpiValue("citation-accuracy")).toBe("0.00");
    expect(kpiValue("pass-rate")).toBe("0.00");
  });

  it("orders runs without a usable update time", async () => {
    seedHistory([
      { runId: "run-a", datasetId: "set-1", updatedAt: "" },
      {
        runId: "run-b",
        datasetId: "set-1",
        updatedAt: "",
        createdAt: "2026-05-18T10:00:00Z",
      },
    ]);
    renderWithProviders(<EvaluationsPage />);

    await waitFor(() => expect(props("recent").items).toHaveLength(2));
    // The recent list falls back to the creation time.
    expect(props("recent").items.map((item) => item.runId)).toEqual([
      "run-b",
      "run-a",
    ]);
  });

  it("clears the active run when the chosen set has no runs", async () => {
    seedHistory([{ runId: "run-a", datasetId: "set-1" }]);
    renderWithProviders(<EvaluationsPage />);
    await waitFor(() => expect(props("recent").activeRunId).toBe("run-a"));

    act(() => props("overview").onSelectSet("set-2"));

    expect(props("overview").selectedSetId).toBe("set-2");
    expect(props("recent").activeRunId).toBeNull();
  });
});

describe("EvaluationsPage edge states", () => {
  it("rejects a manual question reload when there is no set", async () => {
    api.listEvaluationSets.mockResolvedValue(setList([]));
    renderWithProviders(<EvaluationsPage />);
    await waitFor(() => expect(props("sets").isSetsLoading).toBe(false));

    act(() => props("sets").onRetryQuestions());

    await waitFor(() =>
      expect((props("sets").questionsError as Error | null)?.message).toBe(
        "Evaluation set is required.",
      ),
    );
    expect(api.listEvaluationQuestions).not.toHaveBeenCalled();
  });

  it("finishes adding a question after its set disappeared", async () => {
    let finish: (value: unknown) => void = () => {};
    api.createEvaluationQuestion.mockReturnValue(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    renderWithProviders(<EvaluationsPage />);
    await waitFor(() => expect(props("sets").selectedSetId).toBe("set-1"));

    act(() =>
      props("sets").onAddQuestionDraftChange({
        question: "What is the SLA?",
        expectedAnswer: "",
        expectedPage: "",
        tags: "",
      }),
    );
    act(() => props("sets").onAddQuestion());
    await waitFor(() =>
      expect(api.createEvaluationQuestion).toHaveBeenCalled(),
    );

    api.listEvaluationSets.mockResolvedValue(setList([]));
    act(() => props("sets").onRetrySets());
    await waitFor(() => expect(props("sets").selectedSetId).toBeNull());

    await act(async () => finish({}));

    await waitFor(() =>
      expect(props("sets").addQuestionDraft.question).toBe(""),
    );
    await waitFor(() =>
      expect(api.listEvaluationSets).toHaveBeenCalledTimes(3),
    );
    expect(props("sets").addQuestionError).toBeNull();
  });

  it("renders no inspector body when the run response is empty", async () => {
    api.getEvaluationRun.mockResolvedValue(null);
    renderWithProviders(<EvaluationsPage initialRunId="run-1" />);

    await waitFor(() =>
      expect(api.getEvaluationRun).toHaveBeenCalledWith("run-1"),
    );
    await waitFor(() =>
      expect(screen.queryByTestId("run-skeleton")).not.toBeInTheDocument(),
    );
    expect(screen.queryByTestId("run-detail")).not.toBeInTheDocument();
    expect(kpiValue("faithfulness")).toBe("N/A");
  });
});
