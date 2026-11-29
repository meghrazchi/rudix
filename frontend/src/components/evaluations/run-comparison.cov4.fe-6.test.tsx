import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { RunComparisonPanel } from "@/components/evaluations/run-comparison";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({ compareEvaluationRuns: vi.fn() }));

vi.mock("@/lib/api/evaluations", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/evaluations")>();
  return { ...actual, compareEvaluationRuns: api.compareEvaluationRuns };
});

function runSummary(id: string, name: string, status: string) {
  return {
    evaluation_run_id: id,
    evaluation_set_id: "set-1",
    run_name: name,
    status,
    summary: null,
    started_at: null,
    completed_at: null,
    created_at: "2026-06-01T10:00:00Z",
    updated_at: "2026-06-01T10:00:00Z",
    model_profile_key: null,
    provider_type: null,
    provider_profile: null,
  };
}

function caseResult(answer: string) {
  return {
    status: "completed",
    generated_answer: answer,
    failure_reason: null,
    retrieval_score: null,
    faithfulness_score: null,
  };
}

function comparison(runA: ReturnType<typeof caseResult> | null) {
  return {
    run_a: runSummary("run-a", "Baseline", "completed"),
    run_b: runSummary("run-b", "Candidate", "completed"),
    metric_deltas: [],
    regression_count: 0,
    improvement_count: 0,
    total_cases: 1,
    filters_applied: {},
    cases: [
      {
        evaluation_question_id: "q1",
        question: "What is alpha?",
        difficulty: null,
        tags: [],
        run_a: runA,
        run_b: caseResult("New answer"),
        regression: false,
        improvement: false,
      },
    ],
  };
}

describe("RunComparisonPanel expanded answer after a refetch", () => {
  it("follows the refreshed case when its answer or result disappears", async () => {
    api.compareEvaluationRuns.mockResolvedValue(
      comparison(caseResult("Old answer")),
    );
    const { queryClient } = renderWithProviders(
      <RunComparisonPanel runAId="run-a" runBId="run-b" />,
    );
    fireEvent.click(
      (await screen.findAllByRole("button", { name: "View answer" }))[0]!,
    );
    expect(screen.getByText("Old answer")).toBeInTheDocument();

    api.compareEvaluationRuns.mockResolvedValue(comparison(caseResult("")));
    await act(() => queryClient.invalidateQueries());
    expect(await screen.findByText("No answer generated.")).toBeInTheDocument();
    expect(screen.getByText("Answer from Baseline (A)")).toBeInTheDocument();

    api.compareEvaluationRuns.mockResolvedValue(comparison(null));
    await act(() => queryClient.invalidateQueries());
    await waitFor(() =>
      expect(screen.queryByText("Answer from Baseline (A)")).toBeNull(),
    );
    expect(screen.getByText("No result")).toBeInTheDocument();
  });
});
