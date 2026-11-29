import { fireEvent, screen } from "@testing-library/react";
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

describe("RunComparisonPanel edge states", () => {
  it("shows unknown run statuses as given and collapses the B answer", async () => {
    api.compareEvaluationRuns.mockResolvedValue({
      run_a: runSummary("run-a", "Baseline", "paused"),
      run_b: runSummary("run-b", "Candidate", "queued"),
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
          run_a: caseResult("Old answer"),
          run_b: caseResult("New answer"),
          regression: false,
          improvement: false,
        },
      ],
    });
    renderWithProviders(<RunComparisonPanel runAId="run-a" runBId="run-b" />);

    expect((await screen.findByText("paused")).className).toContain(
      "bg-gray-50",
    );
    expect(screen.getByText("queued")).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: "View answer" })[1]!);
    expect(screen.getByText("New answer")).toBeInTheDocument();
    expect(screen.queryByText("Old answer")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Hide answer" }));
    expect(screen.queryByText("New answer")).not.toBeInTheDocument();
  });
});
