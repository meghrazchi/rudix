import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RunNumbers } from "@/components/evaluations/run/RunNumbers";
import { RunSettings } from "@/components/evaluations/run/RunSettings";
import type { RunDetail } from "@/lib/api/evaluation-runs";
import { runDetail } from "@/test/evaluations";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: api.request,
}));

const fake = createFakeApi();
const LANGUAGES = "/evaluations/runs/run-1/language-breakdown";

beforeEach(() => {
  fake.reset();
  api.request.mockImplementation(fake.request);
});

const numbers = (summary: object | null, run: Partial<RunDetail> = {}) =>
  renderWithProviders(
    <RunNumbers run={runDetail({ summary: summary as never, ...run })} />,
  );
const row = (name: string) =>
  screen.getByText(name).closest("tr") as HTMLElement;

describe("numbers of a check", () => {
  it("says when there are none, or not yet", () => {
    numbers(null).unmount();
    numbers({}, { status: "running" });
    expect(
      screen.getByText("The numbers appear when the check is done."),
    ).toBeInTheDocument();
  });

  it("lists only what was measured", () => {
    numbers({ overall_score: 0.8, faithfulness_score: null });
    expect(screen.getByText("Result")).toBeInTheDocument();
    expect(screen.queryByText("True to the sources")).toBeNull();
    expect(screen.queryByText("All measurements")).toBeNull();
  });

  it("compares ways of splitting documents, and names the best", () => {
    numbers({
      comparison_targets: [
        {
          label: "Small",
          overall_score: 0.7,
          chunk_count_total: 1200,
          regression_flags: [{ metric: "faithfulness_score" }],
        },
        { overall_score: 0.9 },
      ],
      best_by_document_type: {
        pdf: { label: "Small", score: 0.7 },
        docx: { score: 0.9 },
      },
    });
    expect(row("Small")).toHaveTextContent("1,200");
    expect(
      within(row("Small")).getByText("True to the sources"),
    ).toBeInTheDocument();
    expect(row("Setup 2")).toHaveTextContent("Nothing");
    expect(screen.getByText("Small (70%)")).toBeInTheDocument();
    expect(screen.getByText("- (90%)")).toBeInTheDocument();
    expect(screen.queryByText("Best by use")).toBeNull();
  });

  it("splits the numbers by language when asked", async () => {
    fake.reply({ [LANGUAGES]: apiFailure(500) });
    numbers({ overall_score: 0.8 });
    expect(fake.calls).toHaveLength(0);
    fireEvent.click(screen.getByText("By language"));
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({
      [LANGUAGES]: {
        items: [
          {
            language: "de",
            question_count: 2,
            has_insufficient_coverage: true,
            retrieval_hit_rate: 0.5,
          },
          { language: "nl", question_count: 12 },
        ],
      },
    });
    fireEvent.click(retry);
    await screen.findByText("German");
    expect(row("German")).toHaveTextContent("2 (too few to be sure)");
    expect(row("nl")).toHaveTextContent("12");
  });
});

describe("all measurements", () => {
  const REPORT = {
    metrics: {
      retrieval: {
        hit_rate_at_k: {
          value: 0.9,
          n: 20,
          ci: { low: 0.8, high: 0.95 },
          method: "heuristic",
        },
        mrr: { value: null },
      },
      judge: { faithfulness: { value: 0.6, method: "judge", n: 20 } },
    },
    refusal: { accuracy: { value: 1 } },
    breakdowns: {
      question_language: {
        de: { metrics: { retrieval: { mrr: { value: 0.4, n: 3 } } } },
        fr: {},
      },
    },
  };

  it("says how sure each number is and who measured it", () => {
    numbers({ overall_score: 0.8, metric_report: REPORT });
    expect(row("Right source found")).toHaveTextContent("80% to 95%");
    expect(row("Right source found")).toHaveTextContent("Fixed rules");
    expect(row("True to the sources")).toHaveTextContent("AI judge");
    expect(row("Declined when it should")).toHaveTextContent("-");
    // Nothing was measured, so nothing is listed.
    expect(screen.queryByText("Right source near the top")).toBeNull();
    fireEvent.change(
      screen.getByRole("combobox", { name: "Group of questions" }),
      { target: { value: "question_language=de" } },
    );
    expect(row("Right source near the top")).toHaveTextContent("40%");
    fireEvent.change(
      screen.getByRole("combobox", { name: "Group of questions" }),
      { target: { value: "question_language=fr" } },
    );
    expect(screen.getByText("Nothing matches")).toBeInTheDocument();
  });

  it("shows the report of the chosen setup", async () => {
    numbers({
      comparison_targets: [
        { label: "Small", metric_report: REPORT },
        {
          metric_report: {
            metrics: { answer: { language_match: { value: 0.3 } } },
          },
        },
      ],
    });
    fireEvent.change(screen.getByRole("combobox", { name: "Setup" }), {
      target: { value: "1" },
    });
    await waitFor(() => expect(row("Right language")).toHaveTextContent("30%"));
  });
});

describe("settings of a check", () => {
  const settings = (run: Partial<RunDetail>) =>
    renderWithProviders(<RunSettings run={runDetail(run)} />);
  const value = (label: string) =>
    screen.getByText(label, { selector: "dt" }).nextSibling?.textContent;

  it("names a default as one", () => {
    settings({ config: {}, engine: "v1" });
    expect(value("Model")).toBe("Standard");
    expect(value("Number of passages")).toBe("Standard");
    expect(value("Only these documents")).toBe("All documents");
    expect(value("Rating by an AI judge")).toBe("No");
    expect(screen.queryByText("Cost limit (USD)")).toBeNull();
    expect(screen.queryByText("Tokens")).toBeNull();
    fireEvent.click(screen.getByText("Details for support"));
    expect(screen.getByText("ID of the check")).toBeInTheDocument();
    expect(screen.queryByText("Error code")).toBeNull();
  });

  it("shows what was chosen", () => {
    settings({
      config: {
        model_name: "big",
        top_k: 8,
        rerank: false,
        selected_document_ids: ["a", "b"],
        comparison_targets: [{ label: "Small" }, {}],
        metric_options: { faithfulness: true },
        trials: 3,
        split: "test",
        max_cost_usd: 2,
      },
      executor: "chat_pipeline",
      totals: { cost_usd: 1, input_tokens: 1000, output_tokens: 500 } as never,
      error_code: "worker_lost",
    });
    expect(value("Model")).toBe("big");
    expect(value("Sort passages again by relevance")).toBe("No");
    expect(value("Only these documents")).toBe("2 documents");
    expect(value("Ways of splitting documents")).toBe("Small, Setup 2");
    expect(value("Rating by an AI judge")).toBe("True to the sources");
    expect(value("Which questions")).toBe("Questions for testing");
    expect(value("How to answer")).toBe("Like the chat");
    expect(value("Cost limit (USD)")).toBe("$2.00");
    expect(value("Tokens")).toBe("1,500");
    fireEvent.click(screen.getByText("Details for support"));
    expect(screen.getByText("Error code")).toBeInTheDocument();
  });

  it("names the defaults of the newer engine", () => {
    settings({ config: {}, model_profile_key: "fast" });
    expect(value("Model")).toBe("fast");
    expect(value("Which questions")).toBe("Standard");
    expect(value("How to answer")).toBe("Standard");
    expect(value("Cost limit (USD)")).toBe("Standard");
  });
});
