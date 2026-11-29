import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ChunkingComparisonPanel } from "@/components/evaluations/chunking-comparison-panel";
import {
  readEvaluationRunHistory,
  writeEvaluationRunHistory,
} from "@/components/evaluations/evaluation-history-storage";
import { EvaluationCasesSection } from "@/components/evaluations/evaluation-run-detail";
import {
  buildCaseViews,
  buildRunListItemFromDetail,
  filterAndSortCaseViews,
  type EvaluationRunHistoryRecord,
} from "@/components/evaluations/evaluation-view-model";
import type {
  EvaluationRunDetailResponse,
  EvaluationRunResultResponse,
} from "@/lib/api/evaluations";
import { renderWithProviders } from "@/test/render";

function result(
  id: string,
  overrides: Partial<EvaluationRunResultResponse> = {},
): EvaluationRunResultResponse {
  return {
    evaluation_result_id: id,
    evaluation_question_id: `question-${id}`,
    question: `Question ${id}`,
    status: "completed",
    generated_answer: null,
    retrieval_score: null,
    faithfulness_score: null,
    citation_accuracy_score: null,
    answer_relevance_score: null,
    latency_ms: null,
    metrics: {},
    failure_reason: null,
    failure_type: null,
    details: {},
    created_at: "2026-06-01T00:00:00Z",
    updated_at: "2026-06-01T00:00:00Z",
    ...overrides,
  };
}

function views(results: EvaluationRunResultResponse[]) {
  return buildCaseViews({ results, questions: [], lowScoreThreshold: 0.5 });
}

beforeEach(() => {
  localStorage.clear();
});

describe("evaluation view model edge values", () => {
  it("falls back for a blank run name and a missing status", () => {
    const run = {
      evaluation_run_id: "abcdefgh-1234",
      evaluation_set_id: "set-123456789",
      status: null,
      config: { run_name: "   " },
      summary: null,
      failure_reason: null,
      failure_type: null,
      started_at: null,
      completed_at: null,
      created_at: "2026-06-01T00:00:00Z",
      updated_at: "2026-06-01T00:00:00Z",
      results: { items: [], total: 0, limit: 20, offset: 0 },
    } as unknown as EvaluationRunDetailResponse;

    expect(
      buildRunListItemFromDetail({ run, dataset: null, source: "live" }),
    ).toMatchObject({
      runName: "Run abcdefgh",
      datasetName: "Set set-1234",
      status: "unknown",
      statusLabel: "Unknown",
    });
  });

  it("tolerates missing details and orders unscored cases last", () => {
    const rows = views([
      result("none-1", {
        details: null as unknown as EvaluationRunResultResponse["details"],
      }),
      result("high", { faithfulness_score: 0.9 }),
      result("none-2"),
      result("low", { faithfulness_score: 0.1 }),
    ]);
    expect(rows[0]!.citations).toEqual([]);

    const order = (sortBy: "quality_asc" | "quality_desc") =>
      filterAndSortCaseViews(rows, { query: "", status: "all", sortBy }).map(
        (row) => row.result.evaluation_result_id,
      );
    expect(order("quality_asc")).toEqual(["low", "high", "none-1", "none-2"]);
    expect(order("quality_desc")).toEqual(["high", "low", "none-1", "none-2"]);
  });
});

describe("evaluation history ordering", () => {
  it("keeps records whose timestamps cannot be parsed", () => {
    const record = (runId: string, updatedAt: string) =>
      ({
        runId,
        datasetId: "set-1",
        updatedAt,
      }) as EvaluationRunHistoryRecord;

    writeEvaluationRunHistory([
      record("bad-1", "not a date"),
      record("good", "2026-06-01T00:00:00Z"),
      record("bad-2", ""),
    ]);

    expect(readEvaluationRunHistory().map((row) => row.runId)).toEqual([
      "good",
      "bad-1",
      "bad-2",
    ]);
  });
});

describe("evaluation case and chunking fallbacks", () => {
  it("links a cited document that has no chunk id", () => {
    renderWithProviders(
      <EvaluationCasesSection
        rows={views([
          result("cited", {
            details: { citations: [{ document_id: "doc 1" }] },
          }),
        ])}
        filters={{ query: "", status: "all", sortBy: "created_desc" }}
        onFilterChange={vi.fn()}
      />,
    );

    expect(screen.getByRole("link")).toHaveAttribute(
      "href",
      "/documents/doc%201?chunk_id=&back=%2Fevaluations",
    );
  });

  it("names an unlabelled best target for a use case as unknown", () => {
    renderWithProviders(
      <ChunkingComparisonPanel
        summaryValue={{
          comparison_targets: [{ label: "Recursive" }],
          best_by_use_case: { support: { score: 0.5 } },
        }}
      />,
    );

    expect(screen.getByText("support").closest("li")).toHaveTextContent(
      /Unknown • 50/,
    );
  });
});
