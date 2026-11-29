import { fireEvent, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  EvaluationCasesSection,
  EvaluationRunDetailSection,
  EvaluationRunDetailSkeleton,
} from "@/components/evaluations/evaluation-run-detail";
import type {
  EvaluationCaseView,
  ResultFilters,
  RunComparison,
} from "@/components/evaluations/evaluation-view-model";
import { renderWithProviders } from "@/test/render";

vi.mock("@/components/evaluations/multilingual-eval-panel", () => ({
  MultilingualEvalPanel: ({ evaluationRunId }: { evaluationRunId: string }) => (
    <div data-testid="multilingual">{evaluationRunId}</div>
  ),
}));

function run(overrides: Record<string, unknown> = {}) {
  return {
    evaluation_run_id: "run-1",
    evaluation_set_id: "set-1",
    status: "completed",
    config: {},
    summary: null,
    failure_reason: null,
    failure_type: null,
    started_at: "2026-06-01T10:00:00Z",
    completed_at: "2026-06-01T10:02:00Z",
    created_at: "2026-06-01T09:59:00Z",
    updated_at: "2026-06-01T10:02:00Z",
    results: { items: [], total: 0, limit: 20, offset: 0 },
    ...overrides,
  } as never;
}

const UNAVAILABLE: RunComparison = {
  available: false,
  baselineLabel: "Baseline",
  latestLabel: "Latest",
  baselineScore: null,
  latestScore: null,
  delta: null,
  message: "No baseline recorded yet.",
};

const AVAILABLE: RunComparison = {
  available: true,
  baselineLabel: "Baseline run",
  latestLabel: "Latest run",
  baselineScore: 0.7,
  latestScore: 0.8,
  delta: 0.1,
  message: "Improved over baseline.",
};

describe("EvaluationRunDetailSection", () => {
  it("renders a completed run with the trace link and multilingual panel", () => {
    renderWithProviders(
      <EvaluationRunDetailSection
        run={run()}
        datasetName="Regression Set"
        comparison={UNAVAILABLE}
        failureReason={null}
        failureType={null}
      />,
    );
    expect(
      screen.getByRole("region", { name: "Run detail" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Dataset: Regression Set")).toBeInTheDocument();
    expect(screen.getByText("2m 0s", { exact: false })).toBeInTheDocument();
    expect(screen.getByText("Baseline comparison")).toBeInTheDocument();
    expect(screen.getByText("No baseline recorded yet.")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Open pipeline trace" }),
    ).toHaveAttribute("href", expect.stringContaining("run-1"));
    expect(screen.getByTestId("multilingual")).toHaveTextContent("run-1");
    expect(screen.queryByText("Model profile")).not.toBeInTheDocument();
    expect(screen.queryByText("Local model metrics")).not.toBeInTheDocument();
  });

  it("falls back to the created time and shows N/A duration while running", () => {
    renderWithProviders(
      <EvaluationRunDetailSection
        run={run({
          status: "RUNNING",
          started_at: null,
          completed_at: null,
        })}
        datasetName="Set"
        comparison={AVAILABLE}
        failureReason="Worker crashed"
        failureType="infra"
      />,
    );
    expect(screen.getByText("Worker crashed (infra)")).toBeInTheDocument();
    expect(screen.getByText("Running")).toBeInTheDocument();
    expect(screen.getByText("Baseline vs latest")).toBeInTheDocument();
    expect(screen.getByText("Baseline run")).toBeInTheDocument();
    expect(screen.getByText("70.0%")).toBeInTheDocument();
    expect(screen.getByText("80.0%")).toBeInTheDocument();
    expect(screen.getByText("+10.0%")).toBeInTheDocument();
    expect(screen.getByText("Improved over baseline.")).toBeInTheDocument();
    expect(screen.queryByTestId("multilingual")).not.toBeInTheDocument();
  });

  it("shows a failure reason without a type and an unknown status", () => {
    renderWithProviders(
      <EvaluationRunDetailSection
        run={run({ status: "weird" })}
        datasetName="Set"
        comparison={UNAVAILABLE}
        failureReason="Boom"
        failureType={null}
      />,
    );
    expect(screen.getByText("Boom")).toBeInTheDocument();
    expect(screen.getByText("Unknown")).toBeInTheDocument();
  });

  it("renders the model profile and local metric cards with warning tones", () => {
    renderWithProviders(
      <EvaluationRunDetailSection
        run={run({
          summary: {
            model_profile: {
              provider_type: "ollama",
              base_model: "llama3",
              source: "org",
              is_local: true,
            },
            invalid_json_rate: 0.1,
            timeout_rate: 0.2,
            fallback_frequency: 0.3,
          },
        })}
        datasetName="Set"
        comparison={UNAVAILABLE}
        failureReason={null}
        failureType={null}
      />,
    );
    expect(screen.getByText("ollama")).toBeInTheDocument();
    expect(screen.getByText("local")).toBeInTheDocument();
    expect(screen.getByText("llama3")).toBeInTheDocument();
    expect(screen.getByText("org")).toBeInTheDocument();
    expect(screen.getByText("10.0%").className).toContain("red");
    expect(screen.getByText("20.0%").className).toContain("red");
    expect(screen.getByText("30.0%").className).toContain("amber");
  });

  it("renders neutral local metrics and placeholder profile fields", () => {
    renderWithProviders(
      <EvaluationRunDetailSection
        run={run({
          summary: {
            model_profile: {},
            invalid_json_rate: 0.01,
            timeout_rate: 0.02,
            fallback_frequency: 0.03,
          },
        })}
        datasetName="Set"
        comparison={UNAVAILABLE}
        failureReason={null}
        failureType={null}
      />,
    );
    expect(screen.getAllByText("—")).toHaveLength(3);
    expect(screen.queryByText("local")).not.toBeInTheDocument();
    expect(screen.getByText("1.0%").className).not.toContain("red");
    expect(screen.getByText("2.0%").className).not.toContain("red");
    expect(screen.getByText("3.0%").className).not.toContain("amber");
  });

  it("only shows the local metrics that exist", () => {
    renderWithProviders(
      <EvaluationRunDetailSection
        run={run({ summary: { timeout_rate: 0 } })}
        datasetName="Set"
        comparison={UNAVAILABLE}
        failureReason={null}
        failureType={null}
      />,
    );
    expect(screen.getByText("Timeout rate")).toBeInTheDocument();
    expect(screen.queryByText("Invalid JSON rate")).not.toBeInTheDocument();
    expect(screen.queryByText("Fallback frequency")).not.toBeInTheDocument();
  });

  it("ignores a non-object model profile", () => {
    renderWithProviders(
      <EvaluationRunDetailSection
        run={run({ summary: { model_profile: "gpt" } })}
        datasetName="Set"
        comparison={UNAVAILABLE}
        failureReason={null}
        failureType={null}
      />,
    );
    expect(screen.queryByText("Model profile")).not.toBeInTheDocument();
  });
});

function caseRow(
  id: string,
  overrides: Record<string, unknown> = {},
  resultOverrides: Record<string, unknown> = {},
): EvaluationCaseView {
  return {
    result: {
      evaluation_result_id: id,
      evaluation_question_id: `q-${id}`,
      question: `Question ${id}`,
      status: "completed",
      generated_answer: `Answer ${id}`,
      retrieval_score: 0.8,
      faithfulness_score: 0.7,
      citation_accuracy_score: 0.6,
      answer_relevance_score: 0.5,
      latency_ms: 250.4,
      metrics: { a: 1 },
      failure_reason: null,
      failure_type: null,
      details: { note: "x" },
      created_at: "2026-06-01T10:00:00Z",
      updated_at: "2026-06-01T10:00:00Z",
      ...resultOverrides,
    },
    expectedAnswer: "Expected text",
    expectedDocumentId: null,
    expectedPageNumber: null,
    qualityScore: 0.75,
    confidenceScore: 0.65,
    citations: [],
    isLowQuality: false,
    ...overrides,
  } as EvaluationCaseView;
}

describe("EvaluationCasesSection", () => {
  const filters: ResultFilters = {
    query: "",
    status: "all",
    sortBy: "created_desc",
  };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows the empty state and emits filter changes", () => {
    const onFilterChange = vi.fn();
    renderWithProviders(
      <EvaluationCasesSection
        rows={[]}
        filters={filters}
        onFilterChange={onFilterChange}
      />,
    );
    expect(
      screen.getByText("No cases match the selected filters."),
    ).toBeInTheDocument();
    expect(screen.getByText("Showing 0 cases")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search cases"), {
      target: { value: "sla" },
    });
    expect(onFilterChange).toHaveBeenLastCalledWith({
      ...filters,
      query: "sla",
    });
    fireEvent.change(screen.getByLabelText("Case status"), {
      target: { value: "low_quality" },
    });
    expect(onFilterChange).toHaveBeenLastCalledWith({
      ...filters,
      status: "low_quality",
    });
    fireEvent.change(screen.getByLabelText("Sort"), {
      target: { value: "latency_desc" },
    });
    expect(onFilterChange).toHaveBeenLastCalledWith({
      ...filters,
      sortBy: "latency_desc",
    });
  });

  it("renders a healthy case with expanded details and no citations", () => {
    renderWithProviders(
      <EvaluationCasesSection
        rows={[caseRow("1")]}
        filters={filters}
        onFilterChange={vi.fn()}
      />,
    );
    expect(screen.getByText("Showing 1 case")).toBeInTheDocument();
    expect(screen.getByText("Expected: Expected text")).toBeInTheDocument();
    expect(screen.getByText("Actual: Answer 1")).toBeInTheDocument();
    expect(screen.getByText("Quality 75.0%")).toBeInTheDocument();
    expect(screen.getByText("Confidence 65.0%")).toBeInTheDocument();
    expect(screen.getByText("Latency: 250 ms")).toBeInTheDocument();
    expect(screen.getByText("Citation link unavailable")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show details" }));
    expect(
      screen.getByText("No citation payload available."),
    ).toBeInTheDocument();
    expect(screen.getByText(/"note": "x"/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Hide details" }));
    expect(
      screen.queryByText("No citation payload available."),
    ).not.toBeInTheDocument();
  });

  it("renders failed and low-quality cases with failure text and sources", () => {
    renderWithProviders(
      <EvaluationCasesSection
        rows={[
          caseRow(
            "f",
            {
              expectedAnswer: null,
              isLowQuality: true,
              citations: [
                {
                  chunkId: "c 1",
                  documentId: "d 1",
                  filename: "policy.pdf",
                  pageNumber: 3,
                  score: 0.923,
                  snippet: null,
                },
                {
                  chunkId: null,
                  documentId: null,
                  filename: null,
                  pageNumber: null,
                  score: null,
                  snippet: null,
                },
              ],
            },
            {
              status: "failed",
              generated_answer: null,
              latency_ms: null,
              failure_reason: "No context",
              failure_type: "retrieval",
              retrieval_score: null,
            },
          ),
          caseRow(
            "g",
            { expectedDocumentId: "exp doc" },
            { status: "mystery", failure_reason: "Odd", failure_type: null },
          ),
          caseRow("h", {
            citations: [
              {
                chunkId: null,
                documentId: "d2",
                filename: null,
                pageNumber: null,
                score: null,
                snippet: null,
              },
            ],
          }),
        ]}
        filters={filters}
        onFilterChange={vi.fn()}
      />,
    );
    const failed = screen
      .getByText("Question f")
      .closest("article") as HTMLElement;
    expect(failed.className).toContain("rose");
    expect(within(failed).getByText("Expected: Unavailable")).toBeVisible();
    expect(within(failed).getByText("Actual: Unavailable")).toBeVisible();
    expect(within(failed).getByText("No context (retrieval)")).toBeVisible();
    expect(within(failed).getByText("Latency: N/A")).toBeVisible();
    expect(
      within(failed).getByRole("link", { name: "Open source document" }),
    ).toHaveAttribute(
      "href",
      "/documents/d%201?chunk_id=c%201&back=%2Fevaluations",
    );
    fireEvent.click(
      within(failed).getByRole("button", { name: "Show details" }),
    );
    expect(
      within(failed).getByText("policy.pdf • page 3 • score 0.92"),
    ).toBeVisible();
    expect(within(failed).getByText("Unknown document")).toBeVisible();

    const odd = screen
      .getByText("Question g")
      .closest("article") as HTMLElement;
    expect(within(odd).getByText("Odd")).toBeVisible();
    expect(within(odd).getByText("Unknown")).toBeVisible();
    expect(
      within(odd).getByRole("link", { name: "Open source document" }),
    ).toHaveAttribute("href", "/documents/exp%20doc?back=%2Fevaluations");

    const noChunk = screen
      .getByText("Question h")
      .closest("article") as HTMLElement;
    expect(
      within(noChunk).getByRole("link", { name: "Open source document" }),
    ).toHaveAttribute("href", "/documents/d2?chunk_id=&back=%2Fevaluations");
  });

  it("renders every recognised case status", () => {
    renderWithProviders(
      <EvaluationCasesSection
        rows={["queued", "running", "completed", "failed", "cancelled"].map(
          (status, i) =>
            caseRow(String(i), {}, { status: ` ${status.toUpperCase()} ` }),
        )}
        filters={filters}
        onFilterChange={vi.fn()}
      />,
    );
    for (const label of [
      "Queued",
      "Running",
      "Completed",
      "Failed",
      "Cancelled",
    ]) {
      expect(screen.getAllByText(label).length).toBeGreaterThan(0);
    }
  });
});

describe("EvaluationRunDetailSkeleton", () => {
  it("renders five placeholder rows", () => {
    const { container } = renderWithProviders(<EvaluationRunDetailSkeleton />);
    expect(container.querySelectorAll(".animate-pulse")).toHaveLength(5);
  });
});
