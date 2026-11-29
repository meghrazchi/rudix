import { onlineManager } from "@tanstack/react-query";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DatasetBuilderPanel } from "@/components/evaluations/dataset-builder";
import type {
  EvaluationQuestionResponse,
  EvaluationSetResponse,
} from "@/lib/api/evaluations";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  listDatasetVersions: vi.fn(),
  listEvaluationQuestions: vi.fn(),
  updateEvaluationQuestion: vi.fn(),
  validateEvaluationDataset: vi.fn(),
  getLanguageCoverage: vi.fn(),
}));

vi.mock("@/lib/api/evaluations", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/evaluations")>();
  return { ...actual, ...api };
});

const SET: EvaluationSetResponse = {
  evaluation_set_id: "set-1",
  name: "Regression suite",
  description: null,
  question_count: 1,
  status: "draft",
  version: 1,
  scope: {},
  created_at: "2026-06-18T10:00:00Z",
  updated_at: "2026-06-18T10:00:00Z",
};

const QUESTION = {
  evaluation_question_id: "q-1",
  evaluation_set_id: "set-1",
  question: "What is RAG?",
  expected_answer: "Retrieval",
  tags: [],
  difficulty: "easy",
  created_at: "2026-06-18T10:00:00Z",
} as unknown as EvaluationQuestionResponse;

describe("DatasetBuilderPanel queued case edit", () => {
  afterEach(() => {
    onlineManager.setOnline(true);
  });

  it("omits a question cleared while the save waited for the network", async () => {
    api.listEvaluationQuestions.mockResolvedValue({
      evaluation_set_id: "set-1",
      items: [QUESTION],
      total: 1,
      limit: 50,
      offset: 0,
    });
    api.validateEvaluationDataset.mockResolvedValue({
      is_valid: true,
      issue_count: 0,
      issues: [],
    });
    api.listDatasetVersions.mockResolvedValue({ items: [] });
    api.getLanguageCoverage.mockResolvedValue({
      items: [],
      unlabelled_count: 0,
      total_question_count: 0,
      coverage_warning_languages: [],
    });
    api.updateEvaluationQuestion.mockResolvedValue({});
    renderWithProviders(
      <DatasetBuilderPanel
        evaluationSet={SET}
        questions={[QUESTION]}
        canManage
        canAdmin
        onRefreshSet={vi.fn()}
        onRefreshQuestions={vi.fn()}
        onSetDeleted={vi.fn()}
        onSetDuplicated={vi.fn()}
      />,
    );
    await screen.findByText("What is RAG?");
    // index 0 edits the dataset, index 1 the first case
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[1]!);
    const dialog = await screen.findByRole("dialog");

    onlineManager.setOnline(false);
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await within(dialog).findByRole("button", { name: "Saving…" });
    fireEvent.change(within(dialog).getByDisplayValue("What is RAG?"), {
      target: { value: "  " },
    });
    expect(api.updateEvaluationQuestion).not.toHaveBeenCalled();
    onlineManager.setOnline(true);

    await waitFor(() =>
      expect(api.updateEvaluationQuestion).toHaveBeenCalledWith(
        "set-1",
        "q-1",
        expect.objectContaining({ question: undefined }),
      ),
    );
  });
});
