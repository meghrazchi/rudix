import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/test/render";

import { RunPage } from "./RunPage";
import {
  apiError,
  OTHER_ID,
  RUN_ID,
  runDetail,
  runItem,
  session,
} from "./test-support";

const api = vi.hoisted(() => ({
  getRun: vi.fn(),
  runAction: vi.fn(),
  exportRun: vi.fn(),
  listRunItems: vi.fn(),
  reviewItem: vi.fn(),
}));
const auth = vi.hoisted(() => ({ useAuthSession: vi.fn() }));
const push = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api/evaluation-runs", () => api);
vi.mock("@/lib/use-auth-session", () => auth);
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const block = (value: number | null, method = "judge") => ({
  value,
  ci: { low: 0.1, high: 0.9 },
  n: 4,
  method,
});
const report = {
  metrics: {
    retrieval: { hit_rate_at_k: { value: 1, method: "heuristic" } },
    judge: { faithfulness: block(0.8), hidden: block(null) },
    answer: { correctness: block(0.5, "custom") },
  },
  refusal: { accuracy: block(1), total: 4 },
  breakdowns: {
    tag: { hr: { metrics: { judge: { faithfulness: block(0.25) } } } },
  },
};

const full = runItem({
  result: {
    generated_answer: "An answer",
    faithfulness_score: 0.5,
    answer_relevance_score: null,
    citation_accuracy_score: 1,
    details: {
      citations: [
        { chunk_id: "c1", filename: "a.pdf", page_number: 2 },
        { document_id: "doc-2" },
      ],
      selected_chunks: [{ chunk_id: "c1", text_snippet: "selected text" }],
      retrieved_chunks: [{ chunk_id: "c2", filename: "b.pdf" }],
      judge: {
        metrics: {
          faithfulness: {
            score: 0.5,
            rationale: "partly",
            claims: [
              { claim: "one", supported: true },
              { claim: "two", supported: false },
            ],
          },
          relevance: { score: null, error: "judge_failed" },
        },
      },
    },
  },
  reviews: [
    {
      metric: "faithfulness",
      override_score: 1,
      judge_score: 0.5,
      reason: "checked",
    },
  ],
});

beforeEach(() => {
  vi.clearAllMocks();
  auth.useAuthSession.mockReturnValue(session("admin"));
  api.getRun.mockResolvedValue(runDetail());
  api.listRunItems.mockResolvedValue({
    items: [full],
    next_cursor: "next",
  });
  api.exportRun.mockResolvedValue(new Blob(["x"]));
  URL.createObjectURL = vi.fn(() => "blob:x");
  URL.revokeObjectURL = vi.fn();
});

describe("RunPage", () => {
  it("cancels an active run and shows progress per target", async () => {
    api.getRun.mockResolvedValue(
      runDetail({
        status: "running",
        outcome: null,
        failure_reason: "slow",
        error_code: "item_failed",
        config: { comparison_targets: [{ label: "Small" }] },
        progress: {
          items_total: 4,
          items_done: 2,
          items_errored: 1,
          targets: [
            { target_index: 0, items_total: 2, items_done: 1 },
            { target_index: 1, items_total: 0, items_done: 0 },
          ],
        },
        totals: {
          input_tokens: 1,
          output_tokens: 1,
          cost_usd: null,
          cost_limit_enforced: false,
        },
      }),
    );
    api.runAction.mockResolvedValue({ evaluation_run_id: RUN_ID });
    renderWithProviders(<RunPage runId={RUN_ID} />);
    expect(await screen.findByText("Small: 1/2 (50%)")).toBeInTheDocument();
    expect(screen.getByText("Target 2: 0/0 (0%)")).toBeInTheDocument();
    expect(screen.getByText(/cost limit is not enforced/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel run" }));
    await waitFor(() =>
      expect(api.runAction).toHaveBeenCalledWith(RUN_ID, "cancel"),
    );
  });

  it("retries, reruns and exports a finished run", async () => {
    api.getRun.mockResolvedValue(
      runDetail({
        progress: { items_total: 2, items_done: 2, items_errored: 1 },
        totals: null,
      }),
    );
    api.runAction.mockResolvedValue({ evaluation_run_id: OTHER_ID });
    renderWithProviders(<RunPage runId={RUN_ID} />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Retry errored items" }),
    );
    await waitFor(() => expect(api.runAction).toHaveBeenCalledTimes(1));
    expect(push).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Run again" }),
      ).not.toBeDisabled(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Run again" }));
    await waitFor(() =>
      expect(push).toHaveBeenCalledWith(`/evaluations/runs/${OTHER_ID}`),
    );
    for (const name of ["Export CSV", "Export JSON"]) {
      await waitFor(() =>
        expect(screen.getByRole("button", { name })).not.toBeDisabled(),
      );
      fireEvent.click(screen.getByRole("button", { name }));
    }
    await waitFor(() => expect(api.exportRun).toHaveBeenCalledTimes(2));
    expect(URL.revokeObjectURL).toHaveBeenCalled();
  });

  it("gives a viewer no run actions and shows errors", async () => {
    auth.useAuthSession.mockReturnValue(session("viewer"));
    api.exportRun.mockRejectedValue(new Error("offline"));
    renderWithProviders(<RunPage runId={RUN_ID} />);
    fireEvent.click(await screen.findByRole("button", { name: "Export CSV" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run again" })).toBeNull();
  });

  it("shows the metric report with targets and breakdowns", async () => {
    api.getRun.mockResolvedValue(
      runDetail({
        summary: {
          comparison_targets: [
            { label: "First", metric_report: report },
            { metric_report: report },
          ],
        },
      }),
    );
    renderWithProviders(<RunPage runId={RUN_ID} />);
    expect(await screen.findByText("judge.faithfulness")).toBeInTheDocument();
    expect(screen.queryByText("judge.hidden")).toBeNull();
    expect(screen.getByText("custom")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Breakdown"), {
      target: { value: "tag=hr" },
    });
    expect(screen.getByText("0.250")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Comparison target"), {
      target: { value: "1" },
    });
  });

  it("reads a report of a run without targets", async () => {
    api.getRun.mockResolvedValue(
      runDetail({ summary: { metric_report: { metrics: {} } } }),
    );
    renderWithProviders(<RunPage runId={RUN_ID} />);
    expect(
      await screen.findByRole("heading", { name: "Metrics" }),
    ).toBeVisible();
    expect(screen.queryByLabelText("Breakdown")).toBeNull();
  });

  it("filters, pages and opens items, and saves a review", async () => {
    api.reviewItem.mockResolvedValue({});
    renderWithProviders(<RunPage runId={RUN_ID} />);
    fireEvent.click(await screen.findByRole("button", { name: "What is it?" }));
    expect(screen.getByText("selected text")).toBeInTheDocument();
    expect(screen.getByText(/a.pdf \(p\. 2\)/)).toBeInTheDocument();
    expect(screen.getByText("partly")).toBeInTheDocument();
    expect(screen.getByText("checked")).toBeInTheDocument();

    const form = screen.getByRole("form", { name: "Override a judge score" });
    fireEvent.submit(form);
    expect(
      await screen.findByText("Enter a number from 0 to 1"),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^Score \(0 to 1\)/), {
      target: { value: "1" },
    });
    fireEvent.change(screen.getByLabelText(/^Reason/), {
      target: { value: "right" },
    });
    fireEvent.submit(form);
    expect(await screen.findByText("Review saved")).toBeInTheDocument();
    expect(api.reviewItem).toHaveBeenCalledWith(RUN_ID, "item-1", {
      metric: "faithfulness",
      score: 1,
      reason: "right",
    });

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(api.listRunItems).toHaveBeenLastCalledWith(
        RUN_ID,
        expect.objectContaining({ cursor: "next" }),
      ),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Previous" }));
    const change = (label: string, value: string) =>
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    change("Status", "errored");
    change("Changed against the reference", "regressed");
    change("Tag", "hr");
    await waitFor(() =>
      expect(api.listRunItems).toHaveBeenLastCalledWith(
        RUN_ID,
        expect.objectContaining({
          status: "errored",
          changed: "regressed",
          tag: "hr",
        }),
      ),
    );
    change("Status", "");
    change("Changed against the reference", "");
    change("Tag", "");
  });

  it("says restricted for hidden answers and errors of an item", async () => {
    api.listRunItems.mockResolvedValue({
      items: [
        runItem({
          status: "errored",
          error_code: "judge_failed",
          answer_restricted: true,
          duration_ms: null,
          result: {
            details: { judge: { metrics: { faithfulness: { score: 1 } } } },
          },
          reviews: undefined,
        }),
        runItem({
          item_id: "item-2",
          question: "Second",
          result: {
            details: { judge: { metrics: { faithfulness: {} } } },
          },
        }),
        runItem({ item_id: "item-3", question: "Third" }),
      ],
      next_cursor: null,
    });
    renderWithProviders(<RunPage runId={RUN_ID} />);
    fireEvent.click(await screen.findByRole("button", { name: "What is it?" }));
    expect(screen.getByRole("note")).toHaveTextContent(/hidden/i);
    expect(screen.getByText("judge_failed")).toBeInTheDocument();
    expect(screen.queryByRole("form")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Second" }));
    expect(screen.getByText("No answer")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Third" }));
    expect(screen.queryByText("Judge verdicts")).toBeNull();
  });

  it("shows results of an older run, restricted ones as such", async () => {
    api.getRun.mockResolvedValue(
      runDetail({
        engine: "v1",
        progress: null,
        results: {
          total: 3,
          items: [
            {
              evaluation_result_id: "a",
              question: "q1",
              generated_answer: "y",
            },
            { evaluation_result_id: "b", question: "q2" },
            {
              evaluation_result_id: "c",
              question: "q3",
              answer_restricted: true,
            },
          ],
        },
      }),
    );
    renderWithProviders(<RunPage runId={RUN_ID} />);
    expect(await screen.findByText("q3")).toBeInTheDocument();
    expect(screen.getByText(/hidden/i)).toBeInTheDocument();
    expect(screen.getByText("No answer")).toBeInTheDocument();
    expect(api.listRunItems).not.toHaveBeenCalled();
  });

  it("shows a forbidden run", async () => {
    api.getRun.mockRejectedValue(apiError(403));
    renderWithProviders(<RunPage runId={RUN_ID} />);
    expect(await screen.findAllByText(/permission|access/i)).not.toHaveLength(
      0,
    );
  });
});
