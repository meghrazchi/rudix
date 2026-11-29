import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  LanguageCoverageTable,
  MultilingualEvalPanel,
} from "@/components/evaluations/multilingual-eval-panel";
import { renderWithProviders } from "@/test/render";

const getLanguageCoverage = vi.fn();
const getLanguageBreakdown = vi.fn();

vi.mock("@/lib/api/evaluations", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/evaluations")>();
  return {
    ...actual,
    getLanguageCoverage: (...a: unknown[]) => getLanguageCoverage(...a),
    getLanguageBreakdown: (...a: unknown[]) => getLanguageBreakdown(...a),
  };
});

function row(overrides: Record<string, unknown>) {
  return {
    language: "en",
    question_count: 10,
    success_count: 9,
    retrieval_hit_rate: 0.9,
    citation_accuracy_score: 0.6,
    faithfulness_score: 0.2,
    answer_relevance_score: null,
    language_adherence_score: 0.75,
    latency_ms_average: 120.4,
    cost_usd_total: 0.01234,
    has_insufficient_coverage: false,
    ...overrides,
  };
}

describe("LanguageCoverageTable", () => {
  beforeEach(() => {
    getLanguageCoverage.mockReset();
    getLanguageBreakdown.mockReset();
  });

  it("shows loading then an error alert when the request fails", async () => {
    getLanguageCoverage.mockRejectedValue(new Error("boom"));
    renderWithProviders(<LanguageCoverageTable evaluationSetId="s1" />);
    expect(screen.getByText("Loading language coverage…")).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Failed to load language coverage.",
    );
    expect(getLanguageCoverage).toHaveBeenCalledWith("s1");
  });

  it("shows the no-labels hint when nothing is labelled", async () => {
    getLanguageCoverage.mockResolvedValue({
      items: [],
      unlabelled_count: 3,
      total_question_count: 3,
      coverage_warning_languages: [],
    });
    renderWithProviders(<LanguageCoverageTable evaluationSetId="s1" />);
    expect(await screen.findByText(/No questions have a/)).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("renders rows, low badge, unlabelled row, warning and total", async () => {
    getLanguageCoverage.mockResolvedValue({
      items: [
        {
          language: "de",
          question_count: 2,
          has_expected_answer_count: 1,
          has_insufficient_coverage: true,
        },
        {
          language: "xx",
          question_count: 8,
          has_expected_answer_count: 8,
          has_insufficient_coverage: false,
        },
      ],
      unlabelled_count: 4,
      total_question_count: 14,
      coverage_warning_languages: ["de"],
    });
    renderWithProviders(<LanguageCoverageTable evaluationSetId="s1" />);
    expect(await screen.findByRole("table")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Insufficient coverage (<5 questions) for: German.",
    );
    expect(screen.getByLabelText("insufficient coverage")).toHaveTextContent(
      "low",
    );
    expect(screen.getByText("xx")).toBeInTheDocument();
    expect(screen.getByText("Unlabelled")).toBeInTheDocument();
    expect(screen.getByText("Total questions: 14")).toBeInTheDocument();
  });

  it("omits the unlabelled row when every question is labelled", async () => {
    getLanguageCoverage.mockResolvedValue({
      items: [
        {
          language: "en",
          question_count: 6,
          has_expected_answer_count: 6,
          has_insufficient_coverage: false,
        },
      ],
      unlabelled_count: 0,
      total_question_count: 6,
      coverage_warning_languages: [],
    });
    renderWithProviders(<LanguageCoverageTable evaluationSetId="s1" />);
    expect(await screen.findByText("English")).toBeInTheDocument();
    expect(screen.queryByText("Unlabelled")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("MultilingualEvalPanel", () => {
  beforeEach(() => {
    getLanguageBreakdown.mockReset();
  });

  it("shows loading then an error when the breakdown fails", async () => {
    getLanguageBreakdown.mockRejectedValue(new Error("boom"));
    renderWithProviders(<MultilingualEvalPanel evaluationRunId="r1" />);
    expect(screen.getByText("Loading language breakdown…")).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Failed to load language breakdown.",
    );
    expect(getLanguageBreakdown).toHaveBeenCalledWith("r1");
  });

  it("shows the hint when only unlabelled rows exist", async () => {
    getLanguageBreakdown.mockResolvedValue({
      items: [row({ language: "unlabelled" })],
      coverage_warning_languages: [],
    });
    renderWithProviders(<MultilingualEvalPanel evaluationRunId="r1" />);
    expect(
      await screen.findByText(/No questions in this run have a language label/),
    ).toBeInTheDocument();
  });

  it("renders metrics with colour bands, badges and formatted values", async () => {
    getLanguageBreakdown.mockResolvedValue({
      items: [
        row({ has_insufficient_coverage: true, language: "fr" }),
        row({ language: "unlabelled", retrieval_hit_rate: null }),
        row({
          language: "es",
          latency_ms_average: null,
          cost_usd_total: null,
          retrieval_hit_rate: Number.NaN,
        }),
      ],
      coverage_warning_languages: ["fr"],
    });
    renderWithProviders(<MultilingualEvalPanel evaluationRunId="r1" />);
    expect((await screen.findAllByText("French")).length).toBe(2);
    expect(screen.getByLabelText("insufficient coverage")).toBeInTheDocument();
    expect(screen.getByText("Unlabelled")).toBeInTheDocument();
    expect(screen.getAllByText("90.0%")[0]).toHaveClass("text-green-700");
    expect(screen.getAllByText("60.0%")[0]).toHaveClass("text-yellow-700");
    expect(screen.getAllByText("20.0%")[0]).toHaveClass("text-red-600");
    expect(screen.getAllByText("120 ms")[0]).toBeInTheDocument();
    expect(screen.getAllByText("$0.0123")[0]).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(3);
  });
});
