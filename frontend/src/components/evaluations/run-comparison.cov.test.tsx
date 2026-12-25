import { beforeEach, describe, expect, it, vi } from "vitest";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { RunComparisonPanel } from "@/components/evaluations/run-comparison";

const api = vi.hoisted(() => ({ compareEvaluationRuns: vi.fn() }));

vi.mock("@/lib/api/evaluations", async (importActual) => {
  const actual = await importActual<typeof import("@/lib/api/evaluations")>();
  return { ...actual, compareEvaluationRuns: api.compareEvaluationRuns };
});

function result(status: string, answer: string | null, extra = {}) {
  return {
    status,
    generated_answer: answer,
    failure_reason: null,
    retrieval_score: 0.5,
    faithfulness_score: 0.25,
    ...extra,
  };
}

function runSummary(id: string, name: string | null, status = "completed") {
  return {
    evaluation_run_id: id,
    evaluation_set_id: "set-1",
    run_name: name,
    status,
    summary: null,
    started_at: "2026-06-01T10:00:00Z",
    completed_at: null,
    created_at: "2026-06-01T10:00:00Z",
    updated_at: "2026-06-01T10:00:00Z",
    model_profile_key: null,
    provider_type: null,
    provider_profile: null,
  };
}

function comparison(overrides: Record<string, unknown> = {}) {
  return {
    run_a: runSummary("aaaaaaaa-1111", "Baseline"),
    run_b: runSummary("bbbbbbbb-2222", null, "failed"),
    metric_deltas: [
      {
        metric: "retrieval_hit_rate",
        label: "Retrieval hit rate",
        run_a_value: 0.8,
        run_b_value: 0.6,
        delta: -0.2,
        is_regression: true,
        is_improvement: false,
      },
      {
        metric: "faithfulness_score",
        label: "Faithfulness",
        run_a_value: 0.5,
        run_b_value: 0.7,
        delta: 0.2,
        is_regression: false,
        is_improvement: true,
      },
      {
        metric: "latency_ms_average",
        label: "Latency",
        run_a_value: 100.4,
        run_b_value: 90.2,
        delta: -10.2,
        is_regression: false,
        is_improvement: false,
      },
      {
        metric: "cost_usd_total",
        label: "Cost",
        run_a_value: 0.1,
        run_b_value: 0.25,
        delta: 0.15,
        is_regression: false,
        is_improvement: false,
      },
      {
        metric: "cost_usd_total",
        label: "Cost down",
        run_a_value: 2.5,
        run_b_value: null,
        delta: -0.05,
        is_regression: false,
        is_improvement: false,
      },
      {
        metric: "latency_ms_average",
        label: "Latency up",
        run_a_value: 5,
        run_b_value: 7,
        delta: 2,
        is_regression: false,
        is_improvement: false,
      },
      {
        metric: "other",
        label: "Nulls",
        run_a_value: null,
        run_b_value: 3.14159,
        delta: null,
        is_regression: false,
        is_improvement: false,
      },
    ],
    regression_count: 1,
    improvement_count: 2,
    total_cases: 4,
    filters_applied: {},
    cases: [
      {
        evaluation_question_id: "q1",
        question: "What is alpha?",
        difficulty: "easy",
        tags: ["geo", "core"],
        run_a: result("completed", "Alpha answer"),
        run_b: result("failed", null, { failure_reason: "timeout" }),
        regression: true,
        improvement: false,
      },
      {
        evaluation_question_id: "q2",
        question: "What is beta?",
        difficulty: "hard",
        tags: [],
        run_a: null,
        run_b: result("completed", "Beta answer"),
        regression: false,
        improvement: true,
      },
      {
        evaluation_question_id: "q3",
        question: "What is gamma?",
        difficulty: null,
        tags: [],
        run_a: result("completed", null, {
          retrieval_score: null,
          faithfulness_score: null,
        }),
        run_b: result("completed", null),
        regression: false,
        improvement: false,
      },
      {
        evaluation_question_id: "q4",
        question: "What is delta?",
        difficulty: "hard",
        tags: [],
        run_a: result("failed", "x"),
        run_b: null,
        regression: false,
        improvement: false,
      },
    ],
    ...overrides,
  };
}

function renderPanel(props: { onClose?: () => void } = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <RunComparisonPanel
        runAId="aaaaaaaa-1111"
        runBId="bbbbbbbb-2222"
        {...props}
      />
    </QueryClientProvider>,
  );
}

describe("RunComparisonPanel", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    api.compareEvaluationRuns.mockResolvedValue(comparison());
  });

  it("renders summary counts, metric deltas, headers and export links", async () => {
    renderPanel();
    expect(await screen.findByText("Metric summary")).toBeInTheDocument();
    expect(screen.getByText("regression")).toBeInTheDocument();
    expect(screen.getByText("improvements")).toBeInTheDocument();
    expect(screen.getByText("total cases")).toBeInTheDocument();

    const hit = screen.getByText("Retrieval hit rate").closest("tr")!;
    expect(hit).toHaveTextContent("80.0%");
    expect(hit).toHaveTextContent("60.0%");
    expect(hit).toHaveTextContent("-20.0%");
    expect(hit).toHaveTextContent("Regression");
    const faith = screen.getByText("Faithfulness").closest("tr")!;
    expect(faith).toHaveTextContent("+20.0%");
    expect(faith).toHaveTextContent("Improvement");
    expect(screen.getByText("Latency").closest("tr")).toHaveTextContent(
      "100 ms90 ms-10 ms",
    );
    expect(screen.getByText("Cost").closest("tr")).toHaveTextContent(
      "$0.1000$0.2500+$0.1500",
    );
    expect(screen.getByText("Cost down").closest("tr")).toHaveTextContent(
      "$2.5000—-$0.0500",
    );
    expect(screen.getByText("Latency up").closest("tr")).toHaveTextContent(
      "+2 ms",
    );
    expect(screen.getByText("Nulls").closest("tr")).toHaveTextContent(
      "—3.14—Unchanged",
    );

    expect(screen.getByRole("link", { name: "Export CSV" })).toHaveAttribute(
      "href",
      "/api/v1/evaluations/compare/export?run_a=aaaaaaaa-1111&run_b=bbbbbbbb-2222&format=csv",
    );
    expect(screen.getByRole("link", { name: "Export JSON" })).toHaveAttribute(
      "href",
      expect.stringContaining("format=json"),
    );
    // label falls back to first 8 chars of id when no run name
    expect(screen.getAllByText("bbbbbbbb").length).toBeGreaterThan(0);
    expect(screen.getByText("A (Baseline)")).toBeInTheDocument();
  });

  it("calls onClose when the close button is pressed", async () => {
    const onClose = vi.fn();
    renderPanel({ onClose });
    await screen.findByText("Metric summary");
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("shows the empty metric message and singular count labels", async () => {
    api.compareEvaluationRuns.mockResolvedValue(
      comparison({ metric_deltas: [], improvement_count: 1, cases: [] }),
    );
    renderPanel();
    expect(
      await screen.findByText("No metric summary available for these runs."),
    ).toBeInTheDocument();
    expect(screen.getByText("improvement")).toBeInTheDocument();
    expect(
      screen.getByText("No cases match the current filters."),
    ).toBeInTheDocument();
    expect(screen.getByText("0 of 0 cases")).toBeInTheDocument();
  });

  it("shows an error state and retries", async () => {
    api.compareEvaluationRuns.mockRejectedValueOnce(new Error("bad"));
    renderPanel();
    expect(await screen.findByText("Unable to load")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Export CSV" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Metric summary")).toBeInTheDocument();
    expect(api.compareEvaluationRuns).toHaveBeenCalledTimes(2);
  });

  it("filters cases by status, search text and difficulty", async () => {
    renderPanel();
    await screen.findByText("What is alpha?");
    expect(screen.getByText("4 of 4 cases")).toBeInTheDocument();
    expect(screen.getAllByText("No result")).toHaveLength(2);

    const status = screen.getByLabelText("Filter by case status");
    fireEvent.change(status, { target: { value: "regression" } });
    expect(screen.getByText("1 of 4 cases")).toBeInTheDocument();
    expect(screen.getByText("What is alpha?")).toBeInTheDocument();

    fireEvent.change(status, { target: { value: "improvement" } });
    expect(screen.getByText("What is beta?")).toBeInTheDocument();
    expect(screen.queryByText("What is alpha?")).toBeNull();

    fireEvent.change(status, { target: { value: "failed_any" } });
    expect(screen.getByText("2 of 4 cases")).toBeInTheDocument();
    expect(screen.getByText("What is delta?")).toBeInTheDocument();

    fireEvent.change(status, { target: { value: "all" } });
    fireEvent.change(screen.getByLabelText("Search cases"), {
      target: { value: "  GAMMA " },
    });
    expect(screen.getByText("1 of 4 cases")).toBeInTheDocument();
    expect(screen.getByText("What is gamma?")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search cases"), {
      target: { value: "zzz" },
    });
    expect(
      screen.getByText("No cases match the current filters."),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search cases"), {
      target: { value: "" },
    });

    fireEvent.change(screen.getByLabelText("Filter by difficulty"), {
      target: { value: "hard" },
    });
    await waitFor(() =>
      expect(api.compareEvaluationRuns).toHaveBeenLastCalledWith(
        "aaaaaaaa-1111",
        "bbbbbbbb-2222",
        { difficulty: "hard" },
      ),
    );
    expect(await screen.findByText("2 of 4 cases")).toBeInTheDocument();
    expect(screen.queryByText("What is alpha?")).toBeNull();
  });

  it("shows the failure reason next to a partial answer", async () => {
    api.compareEvaluationRuns.mockResolvedValue(
      comparison({
        cases: [
          {
            evaluation_question_id: "q9",
            question: "What is omega?",
            difficulty: null,
            tags: [],
            run_a: result("failed", "Partial answer", {
              failure_reason: "context window exceeded",
            }),
            run_b: result("completed", "Full answer"),
            regression: true,
            improvement: false,
          },
        ],
      }),
    );
    renderPanel();
    await screen.findByText("What is omega?");
    fireEvent.click(screen.getAllByRole("button", { name: "View answer" })[0]);
    expect(screen.getByText("Partial answer")).toBeInTheDocument();
    const failure = screen.getByText("Failure:");
    expect(failure.tagName).toBe("SPAN");
    expect(failure.parentElement).toHaveTextContent(
      "Failure: context window exceeded",
    );
  });

  it("expands and collapses answers for each side", async () => {
    renderPanel();
    await screen.findByText("What is alpha?");
    const alphaRow = screen.getByText("What is alpha?").closest("tr")!;
    expect(alphaRow).toHaveTextContent("geo");
    expect(alphaRow).toHaveTextContent("ret 50%");
    expect(alphaRow).toHaveTextContent("faith 25%");

    const views = screen.getAllByRole("button", { name: "View answer" });
    fireEvent.click(views[0]);
    expect(screen.getByText("Alpha answer")).toBeInTheDocument();
    expect(screen.getByText(/Answer from Baseline \(A\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Hide answer" }));
    expect(screen.queryByText("Alpha answer")).toBeNull();

    // beta has only run_b with answer; B side is the first remaining button
    fireEvent.click(screen.getAllByRole("button", { name: "View answer" })[1]);
    expect(screen.getByText("Beta answer")).toBeInTheDocument();
    expect(screen.getByText(/\(B\)/, { selector: "p" })).toBeInTheDocument();
  });

  it("says a hidden answer is restricted, not missing", async () => {
    api.compareEvaluationRuns.mockResolvedValue(
      comparison({
        cases: [
          {
            evaluation_question_id: "q9",
            question: "What is omega?",
            difficulty: null,
            tags: [],
            run_a: result("completed", null, { answer_restricted: true }),
            run_b: result("completed", "Full answer"),
            regression: false,
            improvement: false,
          },
        ],
      }),
    );
    renderPanel();
    await screen.findByText("What is omega?");
    expect(screen.getByText(/cannot see/)).toBeInTheDocument();
    // Only the readable side can be opened.
    expect(screen.getAllByRole("button", { name: "View answer" })).toHaveLength(
      1,
    );
  });
});
