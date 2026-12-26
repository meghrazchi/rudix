import { describe, expect, it } from "vitest";

import {
  buildCaseViews,
  buildRunComparison,
  buildRunListItemFromDetail,
  filterAndSortCaseViews,
  filterAndSortRuns,
  formatCurrency,
  formatDateTime,
  formatDuration,
  formatInteger,
  formatPercent,
  formatSignedPercent,
  runStatusLabel,
  runStatusScreenReaderText,
  type EvaluationCaseView,
  type EvaluationRunListItem,
  type EvaluationRunStatus,
  type ResultFilters,
  type RunFilters,
} from "@/components/evaluations/evaluation-view-model";

function detail(over: Record<string, unknown> = {}) {
  return {
    evaluation_run_id: "12345678-aaaa",
    evaluation_set_id: "abcdefgh-set",
    status: "Completed",
    config: {},
    summary: {},
    results: { items: [], total: 10 },
    started_at: null,
    completed_at: null,
    created_at: "2026-06-01T00:00:00Z",
    updated_at: "2026-06-01T01:00:00Z",
    ...over,
  } as never;
}

describe("formatters", () => {
  it("formats durations across ranges and invalid input", () => {
    expect(formatDuration(null)).toBe("N/A");
    expect(formatDuration(-1)).toBe("N/A");
    expect(formatDuration(Number.NaN)).toBe("N/A");
    expect(formatDuration(250.4)).toBe("250 ms");
    expect(formatDuration(5000)).toBe("5s");
    expect(formatDuration(125_000)).toBe("2m 5s");
    expect(formatDuration(3_725_000)).toBe("1h 2m 5s");
  });

  it("formats percent, currency, integer and date values", () => {
    expect(formatPercent(null)).toBe("N/A");
    expect(formatPercent(0.256)).toBe("25.6%");
    expect(formatPercent(50)).toBe("50.0%");
    expect(formatPercent(-3)).toBe("0.0%");
    expect(formatCurrency(undefined)).toBe("N/A");
    expect(formatCurrency(1.23456)).toBe("$1.2346");
    expect(formatCurrency(-5)).toBe("$0.00");
    expect(formatInteger(null)).toBe("N/A");
    expect(formatInteger(1234.6)).toBe("1,235");
    expect(formatDateTime(null)).toBe("N/A");
    expect(formatDateTime("2026-06-01T00:00:00Z")).not.toBe("N/A");
  });

  it("maps every status to a label and screen reader text", () => {
    const statuses: EvaluationRunStatus[] = [
      "queued",
      "running",
      "completed",
      "failed",
      "cancelled",
      "unknown",
    ];
    expect(statuses.map(runStatusLabel)).toEqual([
      "Queued",
      "Running",
      "Completed",
      "Failed",
      "Cancelled",
      "Unknown",
    ]);
    expect(statuses.map(runStatusScreenReaderText)).toEqual([
      "Run is queued",
      "Run is currently running",
      "Run completed successfully",
      "Run failed",
      "Run was cancelled",
      "Run status unavailable",
    ]);
  });
});

describe("buildRunListItemFromDetail", () => {
  it("builds a fully populated item from summary and config", () => {
    const item = buildRunListItemFromDetail({
      run: detail({
        status: " Canceled ",
        config: { run_name: "Nightly", started_by_email: "a@b.c" },
        summary: {
          overall_score: "85",
          regression_count: 2.4,
          question_success_count: 8,
          question_total_count: 10,
          citation_accuracy_score: 0.9,
          retrieval_score: 0.7,
          latency_ms_average: 120,
          cost_usd_total: 0.5,
          comparison: { baseline_score: 0.5 },
        },
        started_at: "2026-06-01T00:00:00Z",
        completed_at: "2026-06-01T00:00:10Z",
      }),
      dataset: { name: "Golden" } as never,
      source: "live",
    });
    expect(item).toMatchObject({
      runName: "Nightly",
      datasetName: "Golden",
      status: "cancelled",
      statusLabel: "Cancelled",
      score: 0.85,
      regressions: 2,
      startedBy: "a@b.c",
      passRate: 0.8,
      citationAccuracy: 0.9,
      retrievalHitRate: 0.7,
      latencyMsAverage: 120,
      costUsdTotal: 0.5,
      durationMs: 10_000,
      isComparisonAvailable: true,
      source: "live",
    });
  });

  it("falls back to defaults when data is missing", () => {
    const item = buildRunListItemFromDetail({
      run: detail({
        status: "weird",
        config: null,
        summary: null,
        results: { items: [], total: 0 },
      }),
      dataset: null,
      source: "history",
    });
    expect(item).toMatchObject({
      runName: "Run 12345678",
      datasetName: "Set abcdefgh",
      status: "unknown",
      score: null,
      regressions: null,
      startedBy: null,
      passRate: null,
      durationMs: null,
      isComparisonAvailable: false,
    });
  });

  it("derives regression, duration and comparison from alternates", () => {
    const base = {
      dataset: null,
      source: "live",
    } as const;
    expect(
      buildRunListItemFromDetail({
        ...base,
        run: detail({ summary: { score_delta: -0.1, latency_ms_total: 900 } }),
      }),
    ).toMatchObject({
      regressions: 1,
      durationMs: 900,
      isComparisonAvailable: true,
    });
    expect(
      buildRunListItemFromDetail({
        ...base,
        run: detail({ summary: { score_delta: 0.1 } }),
      }).regressions,
    ).toBeNull();
    expect(
      buildRunListItemFromDetail({
        ...base,
        run: detail({
          started_at: "nope",
          completed_at: "2026-06-01T00:00:10Z",
          config: { name: "N", started_by: "x", label: "L" },
          summary: { question_success_count: 1, quality_score: "bad" },
        }),
      }),
    ).toMatchObject({ durationMs: null, runName: "N", startedBy: "x" });
    expect(
      buildRunListItemFromDetail({
        ...base,
        run: detail({
          config: { label: "L" },
          started_at: "2026-06-01T00:00:10Z",
          completed_at: "2026-06-01T00:00:00Z",
        }),
      }),
    ).toMatchObject({ runName: "L", durationMs: 0 });
  });

  it("maps remaining statuses", () => {
    const status = (s: string) =>
      buildRunListItemFromDetail({
        run: detail({ status: s }),
        dataset: null,
        source: "live",
      }).status;
    expect(
      [
        "queued",
        "running",
        "failed",
        "completed",
        "canceled",
        "cancelling",
      ].map(status),
    ).toEqual([
      "queued",
      "running",
      "failed",
      "completed",
      "cancelled",
      "running",
    ]);
  });
});

function run(
  id: string,
  over: Partial<EvaluationRunListItem> = {},
): EvaluationRunListItem {
  return {
    runId: id,
    runName: `Run ${id}`,
    datasetId: "d1",
    datasetName: "Dataset One",
    status: "completed",
    statusLabel: "Completed",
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
    createdAt: "2026-06-01T00:00:00Z",
    updatedAt: "2026-06-01T00:00:00Z",
    isComparisonAvailable: false,
    source: "live",
    ...over,
  };
}

const baseFilters: RunFilters = {
  query: "",
  status: "all",
  datasetId: "all",
  owner: "all",
  dateFrom: "",
  dateTo: "",
  sortBy: "created_desc",
};

describe("filterAndSortRuns", () => {
  const runs = [
    run("a", {
      createdAt: "2026-06-01T00:00:00Z",
      score: 0.5,
      startedBy: "me",
    }),
    run("b", {
      createdAt: "2026-06-03T00:00:00Z",
      score: 0.9,
      status: "failed",
      statusLabel: "Failed",
      datasetId: "d2",
      datasetName: "Other",
    }),
    run("c", { createdAt: "2026-06-02T00:00:00Z", score: null }),
    run("d", { createdAt: "bad-date", score: 0.5 }),
  ];
  const ids = (r: EvaluationRunListItem[]) => r.map((x) => x.runId);

  it("sorts by every option", () => {
    expect(ids(filterAndSortRuns(runs, baseFilters))).toEqual([
      "b",
      "c",
      "a",
      "d",
    ]);
    expect(
      ids(filterAndSortRuns(runs, { ...baseFilters, sortBy: "created_asc" })),
    ).toEqual(["d", "a", "c", "b"]);
    expect(
      ids(filterAndSortRuns(runs, { ...baseFilters, sortBy: "score_desc" })),
    ).toEqual(["b", "a", "d", "c"]);
    expect(
      ids(filterAndSortRuns(runs, { ...baseFilters, sortBy: "score_asc" })),
    ).toEqual(["a", "d", "b", "c"]);
    expect(
      ids(filterAndSortRuns(runs, { ...baseFilters, sortBy: "status_asc" })),
    ).toEqual(["c", "a", "d", "b"]);
  });

  it("filters by query, status, dataset, owner and date range", () => {
    const f = (o: Partial<RunFilters>) =>
      ids(filterAndSortRuns(runs, { ...baseFilters, ...o }));
    expect(f({ query: " OTHER " })).toEqual(["b"]);
    expect(f({ query: "run c" })).toEqual(["c"]);
    expect(f({ status: "failed" })).toEqual(["b"]);
    expect(f({ datasetId: "d2" })).toEqual(["b"]);
    expect(f({ owner: "me" })).toEqual(["a"]);
    expect(f({ owner: "unavailable" })).toEqual(["b", "c", "d"]);
    expect(f({ dateFrom: "2026-06-02" })).toEqual(["b", "c"]);
    expect(f({ dateTo: "2026-06-02" })).toEqual(["c", "a"]);
    expect(f({ dateFrom: "2026-06-02", dateTo: "2026-06-02" })).toEqual(["c"]);
  });
});

function caseRow(over: Record<string, unknown> = {}) {
  return {
    evaluation_result_id: "res-1",
    evaluation_question_id: "q1",
    question: "What is X?",
    generated_answer: "X is y",
    status: "completed",
    latency_ms: 100,
    created_at: "2026-06-01T00:00:00Z",
    faithfulness_score: 0.8,
    answer_relevance_score: 0.6,
    citation_accuracy_score: null,
    retrieval_score: null,
    details: {},
    metrics: {},
    ...over,
  };
}

describe("buildCaseViews", () => {
  it("joins expectations, scores, confidence and citations", () => {
    const [view, bare] = buildCaseViews({
      results: [
        caseRow({
          metrics: { confidence_score: "0.9" },
          details: {
            citations: [
              {
                chunk_id: " c1 ",
                document_id: "d1",
                filename: "f.pdf",
                page_number: 3,
                similarity_score: 0.4,
                snippet: "snip",
              },
              "junk",
              [],
            ],
          },
        }),
        caseRow({
          evaluation_question_id: "q2",
          faithfulness_score: null,
          answer_relevance_score: null,
          details: {
            confidence: 80,
            context: { citations: [{ chunk_id: "c2", score: 0.1 }] },
          },
        }),
      ] as never,
      questions: [
        {
          evaluation_question_id: "q1",
          expected_answer: "X is y",
          expected_document_id: "d1",
          expected_page_number: 3,
        },
      ] as never,
      lowScoreThreshold: 0.8,
    });
    expect(view.expectedAnswer).toBe("X is y");
    expect(view.expectedDocumentId).toBe("d1");
    expect(view.expectedPageNumber).toBe(3);
    expect(view.qualityScore).toBeCloseTo(0.7);
    expect(view.isLowQuality).toBe(true);
    expect(view.confidenceScore).toBeCloseTo(0.9);
    expect(view.citations).toEqual([
      {
        chunkId: "c1",
        documentId: "d1",
        filename: "f.pdf",
        pageNumber: 3,
        score: 0.4,
        snippet: "snip",
      },
    ]);
    expect(bare.expectedAnswer).toBeNull();
    expect(bare.qualityScore).toBeNull();
    expect(bare.isLowQuality).toBe(false);
    expect(bare.confidenceScore).toBeCloseTo(0.8);
    expect(bare.citations[0]).toMatchObject({ chunkId: "c2", score: 0.1 });
  });
});

describe("filterAndSortCaseViews", () => {
  const views: EvaluationCaseView[] = buildCaseViews({
    results: [
      caseRow({
        evaluation_result_id: "r1",
        question: "Alpha?",
        latency_ms: 300,
        created_at: "2026-06-01T00:00:00Z",
        faithfulness_score: 0.9,
      }),
      caseRow({
        evaluation_result_id: "r2",
        question: "Beta?",
        status: "failed",
        latency_ms: null,
        created_at: "2026-06-03T00:00:00Z",
        faithfulness_score: 0.1,
        answer_relevance_score: 0.1,
        generated_answer: null,
      }),
      caseRow({
        evaluation_result_id: "r3",
        question: "Gamma?",
        latency_ms: 50,
        created_at: "2026-06-02T00:00:00Z",
        faithfulness_score: null,
        answer_relevance_score: null,
      }),
    ] as never,
    questions: [
      { evaluation_question_id: "q1", expected_answer: "Zebra" },
    ] as never,
    lowScoreThreshold: 0.5,
  });
  const base: ResultFilters = {
    query: "",
    status: "all",
    sortBy: "created_desc",
  };
  const ids = (r: EvaluationCaseView[]) =>
    r.map((x) => x.result.evaluation_result_id);

  it("filters by status and query", () => {
    const f = (o: Partial<ResultFilters>) =>
      ids(filterAndSortCaseViews(views, { ...base, ...o }));
    expect(f({ status: "failed" })).toEqual(["r2"]);
    expect(f({ status: "completed" })).toEqual(["r3", "r1"]);
    expect(f({ status: "low_quality" })).toEqual(["r2"]);
    expect(f({ query: "GAMMA" })).toEqual(["r3"]);
    expect(f({ query: "zebra" })).toEqual(["r2", "r3", "r1"]);
    expect(f({ query: "x is y" })).toEqual(["r3", "r1"]);
    expect(f({ query: "r2" })).toEqual(["r2"]);
    expect(f({ query: "nothing" })).toEqual([]);
  });

  it("sorts by latency and quality", () => {
    const s = (sortBy: ResultFilters["sortBy"]) =>
      ids(filterAndSortCaseViews(views, { ...base, sortBy }));
    expect(s("latency_desc")).toEqual(["r1", "r3", "r2"]);
    expect(s("latency_asc")).toEqual(["r3", "r1", "r2"]);
    expect(s("quality_asc")).toEqual(["r2", "r1", "r3"]);
    expect(s("quality_desc")).toEqual(["r1", "r2", "r3"]);
  });
});

describe("buildRunComparison", () => {
  it("reports unavailable when nothing usable is present", () => {
    const c = buildRunComparison("not an object");
    expect(c).toMatchObject({
      available: false,
      baselineScore: null,
      latestScore: null,
      delta: null,
      baselineLabel: "Baseline",
      latestLabel: "Latest",
    });
    expect(c.message).toMatch(/not available/);
  });

  it("reads nested comparison data with labels", () => {
    const c = buildRunComparison({
      comparison: {
        baseline_score: 0.5,
        latest_score: 0.75,
        score_delta: 0.25,
        baseline_label: "v1",
        latest_label: "v2",
      },
    });
    expect(c).toMatchObject({
      available: true,
      baselineScore: 0.5,
      latestScore: 0.75,
      delta: 0.25,
      baselineLabel: "v1",
      latestLabel: "v2",
    });
  });

  it("falls back to top-level summary keys and labels", () => {
    const c = buildRunComparison({
      comparison_baseline_score: 40,
      overall_score: 0.6,
      baseline_label: "main",
      latest_label: "branch",
    });
    expect(c).toMatchObject({
      available: true,
      baselineScore: 0.4,
      latestScore: 0.6,
      delta: null,
      baselineLabel: "main",
      latestLabel: "branch",
    });
  });

  // Regression: the delta used to go through normalizeRate, which clamps to
  // [0, 1], so a regression of -0.2 was shown as 0.
  it("keeps the sign of a negative score delta", () => {
    const c = buildRunComparison({
      comparison: { baseline_score: 0.8, latest_score: 0.6, score_delta: -0.2 },
    });
    expect(c.delta).toBeCloseTo(-0.2);
  });

  it("treats percentage-point deltas as fractions and keeps their sign", () => {
    expect(buildRunComparison({ score_delta: -20 }).delta).toBeCloseTo(-0.2);
    expect(buildRunComparison({ score_delta: 15 }).delta).toBeCloseTo(0.15);
    expect(buildRunComparison({ score_delta: -500 }).delta).toBe(-1);
  });

  it("formats signed deltas", () => {
    expect(formatSignedPercent(-0.2)).toBe("-20.0%");
    expect(formatSignedPercent(0.05)).toBe("+5.0%");
    expect(formatSignedPercent(0)).toBe("0.0%");
    expect(formatSignedPercent(null)).toBe("N/A");
    expect(formatSignedPercent(Number.NaN)).toBe("N/A");
  });
});
