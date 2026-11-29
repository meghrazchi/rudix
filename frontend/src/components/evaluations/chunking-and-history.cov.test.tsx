import { screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChunkingComparisonPanel } from "@/components/evaluations/chunking-comparison-panel";
import {
  readEvaluationRunHistory,
  upsertEvaluationRunHistory,
  writeEvaluationRunHistory,
} from "@/components/evaluations/evaluation-history-storage";
import type { EvaluationRunHistoryRecord } from "@/components/evaluations/evaluation-view-model";
import { renderWithProviders } from "@/test/render";

describe("ChunkingComparisonPanel", () => {
  it("renders nothing without comparison targets", () => {
    for (const value of [
      null,
      "text",
      [],
      {},
      { comparison_targets: "nope" },
      { comparison_targets: [] },
      { comparison_targets: [null, 3, "x"] },
    ]) {
      const { container, unmount } = renderWithProviders(
        <ChunkingComparisonPanel summaryValue={value} />,
      );
      expect(container).toBeEmptyDOMElement();
      unmount();
    }
  });

  it("renders fallbacks for sparse targets and no breakdowns", () => {
    renderWithProviders(
      <ChunkingComparisonPanel
        summaryValue={{
          comparison_targets: [{}, { label: "  " }],
          best_by_document_type: [],
          best_by_use_case: "bad",
        }}
      />,
    );
    expect(screen.getByText("2 targets")).toBeInTheDocument();
    expect(screen.getByText("Target 1")).toBeInTheDocument();
    expect(screen.getByText("Target 2")).toBeInTheDocument();
    expect(screen.getAllByText("Version unavailable")).toHaveLength(2);
    expect(screen.getAllByText("Unknown")).toHaveLength(2);
    expect(screen.getAllByText("Clear")).toHaveLength(2);
    expect(screen.getAllByText("N/A").length).toBeGreaterThan(5);
    expect(screen.queryByText("Best by document type")).not.toBeInTheDocument();
  });

  it("renders metrics, regression flags and best-by breakdowns", () => {
    renderWithProviders(
      <ChunkingComparisonPanel
        summaryValue={{
          comparison_targets: [
            {
              label: "Recursive",
              profile_version: "v3",
              chunking_strategy: "recursive",
              overall_score: 0.85,
              retrieval_hit_rate: "0.5",
              citation_accuracy_score: 0.75,
              faithfulness_score: "abc",
              chunk_count_total: 1234.4,
              chunk_tokens_average: 256,
              not_found_rate: 0.1,
              regression_flags: [
                { metric: "faithfulness", value: 0.4 },
                { value: 0.2 },
                null,
              ],
            },
          ],
          best_by_document_type: {
            pdf: { label: "Recursive", score: 0.9 },
            txt: { score: 0.5 },
            skipped: "not a record",
          },
          best_by_use_case: {
            qa: { label: "Semantic", score: 0.8 },
          },
        }}
      />,
    );
    expect(screen.getByText("1 target")).toBeInTheDocument();
    expect(screen.getByText("Recursive", { selector: "div" })).toBeVisible();
    expect(screen.getByText("v3")).toBeInTheDocument();
    expect(screen.getByText("recursive")).toBeInTheDocument();
    expect(screen.getByText("85.0%")).toBeInTheDocument();
    expect(screen.getByText("50.0%")).toBeInTheDocument();
    expect(screen.getByText("1,234")).toBeInTheDocument();
    expect(screen.getByText("256")).toBeInTheDocument();
    expect(screen.getByText(/faithfulness: 40\.0%/)).toBeInTheDocument();
    expect(screen.getByText(/metric: 20\.0%/)).toBeInTheDocument();
    expect(screen.queryByText("Clear")).not.toBeInTheDocument();
    expect(screen.getByText("Best by document type")).toBeInTheDocument();
    expect(screen.getByText("pdf")).toBeInTheDocument();
    expect(screen.getByText(/Recursive • 90\.0%/)).toBeInTheDocument();
    expect(screen.getByText(/Unknown • 50\.0%/)).toBeInTheDocument();
    expect(screen.queryByText("skipped")).not.toBeInTheDocument();
    expect(screen.getByText(/Semantic • 80\.0%/)).toBeInTheDocument();
  });

  it("shows the empty hint for the side without data", () => {
    renderWithProviders(
      <ChunkingComparisonPanel
        summaryValue={{
          comparison_targets: [{ label: "A" }],
          best_by_use_case: { qa: { label: "Semantic", score: 0.8 } },
        }}
      />,
    );
    expect(
      screen.getByText("No document-type breakdown available."),
    ).toBeInTheDocument();
    renderWithProviders(
      <ChunkingComparisonPanel
        summaryValue={{
          comparison_targets: [{ label: "B" }],
          best_by_document_type: { pdf: { label: "X", score: 0.1 } },
        }}
      />,
    );
    expect(
      screen.getByText("No use-case breakdown available."),
    ).toBeInTheDocument();
  });
});

const KEY = "rudix.evaluations.run-history.v1";

function record(runId: string, updatedAt: string): EvaluationRunHistoryRecord {
  return {
    runId,
    runName: `Run ${runId}`,
    datasetId: "ds-1",
    datasetName: "Dataset",
    status: "completed",
    score: 0.5,
    regressions: 0,
    startedBy: null,
    passRate: null,
    citationAccuracy: null,
    retrievalHitRate: null,
    latencyMsAverage: null,
    costUsdTotal: null,
    durationMs: null,
    startedAt: null,
    completedAt: null,
    createdAt: updatedAt,
    updatedAt,
    isComparisonAvailable: false,
  } as EvaluationRunHistoryRecord;
}

describe("evaluation run history storage", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("returns an empty list for missing, malformed or non-array data", () => {
    expect(readEvaluationRunHistory()).toEqual([]);
    window.localStorage.setItem(KEY, "{not json");
    expect(readEvaluationRunHistory()).toEqual([]);
    window.localStorage.setItem(KEY, JSON.stringify({ runId: "r" }));
    expect(readEvaluationRunHistory()).toEqual([]);
  });

  it("drops invalid rows and caps the list at 30", () => {
    const valid = Array.from({ length: 35 }, (_, i) =>
      record(`r${i}`, "2026-06-01T00:00:00Z"),
    );
    window.localStorage.setItem(
      KEY,
      JSON.stringify([null, "x", [], { runId: 1, datasetId: "d" }, ...valid]),
    );
    const read = readEvaluationRunHistory();
    expect(read).toHaveLength(30);
    expect(read[0].runId).toBe("r0");
  });

  it("deduplicates by run id, sorts newest first and tolerates bad dates", () => {
    writeEvaluationRunHistory([
      record("old", "2026-01-01T00:00:00Z"),
      record("new", "2026-06-01T00:00:00Z"),
      record("bad", "not-a-date"),
      record("old", "2026-03-01T00:00:00Z"),
    ]);
    const stored = JSON.parse(window.localStorage.getItem(KEY) ?? "[]");
    expect(stored.map((r: { runId: string }) => r.runId)).toEqual([
      "new",
      "old",
      "bad",
    ]);
    expect(stored[1].updatedAt).toBe("2026-03-01T00:00:00Z");
  });

  it("upserts a record in front of the existing history", () => {
    writeEvaluationRunHistory([record("a", "2026-01-01T00:00:00Z")]);
    const next = upsertEvaluationRunHistory(
      record("b", "2026-02-01T00:00:00Z"),
    );
    expect(next.map((r) => r.runId)).toEqual(["b", "a"]);
    const updated = upsertEvaluationRunHistory({
      ...record("a", "2026-05-01T00:00:00Z"),
      score: 0.9,
    });
    expect(updated.map((r) => r.runId)).toEqual(["a", "b"]);
    expect(updated[0].score).toBe(0.9);
  });

  it("does nothing without browser storage", () => {
    vi.spyOn(window, "localStorage", "get").mockReturnValue(
      undefined as unknown as Storage,
    );
    expect(readEvaluationRunHistory()).toEqual([]);
    expect(() =>
      writeEvaluationRunHistory([record("a", "2026-01-01T00:00:00Z")]),
    ).not.toThrow();
  });
});
