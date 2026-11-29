import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DatasetBuilderPanel } from "@/components/evaluations/dataset-builder";
import type {
  EvaluationQuestionResponse,
  EvaluationSetResponse,
} from "@/lib/api/evaluations";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  deleteEvaluationQuestion: vi.fn(),
  deleteEvaluationSet: vi.fn(),
  duplicateEvaluationSet: vi.fn(),
  importEvaluationCases: vi.fn(),
  listDatasetVersions: vi.fn(),
  listEvaluationQuestions: vi.fn(),
  publishEvaluationSet: vi.fn(),
  updateEvaluationQuestion: vi.fn(),
  updateEvaluationSet: vi.fn(),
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

const never = () => new Promise(() => undefined);

function page(total: number) {
  return {
    evaluation_set_id: "set-1",
    items: [QUESTION],
    total,
    limit: 50,
    offset: 0,
  };
}

function renderPanel() {
  return renderWithProviders(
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
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  api.listEvaluationQuestions.mockResolvedValue(page(1));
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
});

describe("DatasetBuilderPanel edge states", () => {
  it("clears a case difficulty", async () => {
    api.updateEvaluationQuestion.mockResolvedValue({});
    renderPanel();
    await screen.findByText("What is RAG?");
    // index 0 edits the dataset, index 1 the first case
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[1]!);
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByRole("combobox"), {
      target: { value: "" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(api.updateEvaluationQuestion).toHaveBeenCalledWith(
        "set-1",
        "q-1",
        {
          question: "What is RAG?",
          expected_answer: "Retrieval",
          difficulty: null,
          tags: [],
        },
      ),
    );
  });

  it("restores an empty description on cancel and locks save while pending", async () => {
    api.updateEvaluationSet.mockImplementation(never);
    renderPanel();
    await screen.findByText("Regression suite");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]!);
    fireEvent.change(screen.getByPlaceholderText("Description (optional)"), {
      target: { value: "draft text" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]!);
    expect(screen.getByPlaceholderText("Description (optional)")).toHaveValue(
      "",
    );

    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("locks the confirmation while the dataset is deleted", async () => {
    api.deleteEvaluationSet.mockImplementation(never);
    renderPanel();
    fireEvent.click(
      await screen.findByRole("button", { name: "Delete dataset" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));

    expect(
      await screen.findByRole("button", { name: "Deleting…" }),
    ).toBeDisabled();
  });

  it("locks load more while the next page is fetched", async () => {
    api.listEvaluationQuestions
      .mockResolvedValueOnce(page(2))
      .mockImplementation(never);
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "Load more" }));

    expect(
      await screen.findByRole("button", { name: "Loading…" }),
    ).toBeDisabled();
    expect(api.listEvaluationQuestions).toHaveBeenLastCalledWith("set-1", {
      limit: expect.any(Number),
      offset: 1,
    });
  });
});
