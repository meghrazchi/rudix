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

function makeSet(
  overrides: Record<string, unknown> = {},
): EvaluationSetResponse {
  return {
    evaluation_set_id: "set-1",
    name: "Regression suite",
    description: "Nightly checks",
    status: "draft",
    version: 2,
    scope: {},
    ...overrides,
  } as unknown as EvaluationSetResponse;
}

function makeQuestion(
  overrides: Record<string, unknown> = {},
): EvaluationQuestionResponse {
  return {
    evaluation_question_id: "q-1",
    evaluation_set_id: "set-1",
    question: "What is RAG?",
    expected_answer: "Retrieval",
    tags: ["a", "b"],
    difficulty: "easy",
    created_at: "2026-06-18T10:00:00Z",
    ...overrides,
  } as unknown as EvaluationQuestionResponse;
}

type Props = {
  set?: EvaluationSetResponse;
  questions?: EvaluationQuestionResponse[];
  canManage?: boolean;
  canAdmin?: boolean;
};

const callbacks = {
  onRefreshSet: vi.fn(),
  onRefreshQuestions: vi.fn(),
  onSetDeleted: vi.fn(),
  onSetDuplicated: vi.fn(),
};

function renderPanel({
  set = makeSet(),
  questions = [makeQuestion()],
  canManage = true,
  canAdmin = true,
}: Props = {}) {
  api.listEvaluationQuestions.mockResolvedValue({
    evaluation_set_id: "set-1",
    items: questions,
    total: questions.length,
    limit: 50,
    offset: 0,
  });
  return renderWithProviders(
    <DatasetBuilderPanel
      evaluationSet={set}
      questions={questions}
      canManage={canManage}
      canAdmin={canAdmin}
      {...callbacks}
    />,
  );
}

describe("DatasetBuilderPanel coverage", () => {
  beforeEach(() => {
    Object.values(api).forEach((fn) => fn.mockReset());
    Object.values(callbacks).forEach((fn) => fn.mockReset());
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

  it("shows validation loading, valid text, and the empty versions hint", async () => {
    renderPanel();
    expect(screen.getByText("Validating dataset…")).toBeInTheDocument();
    expect(screen.getByText("Loading versions…")).toBeInTheDocument();
    expect(
      await screen.findByText("Dataset is valid — no issues found."),
    ).toBeInTheDocument();
    expect(
      await screen.findByText(/No published versions yet/),
    ).toBeInTheDocument();
  });

  it("lists validation issues (capped at five) and published versions", async () => {
    api.validateEvaluationDataset.mockResolvedValue({
      is_valid: false,
      issue_count: 7,
      issues: Array.from({ length: 7 }, (_, i) => ({
        evaluation_question_id: `q${i}`,
        issue_type: "missing_expected_answer",
        question_preview: `Preview ${i}`,
      })),
    });
    api.listDatasetVersions.mockResolvedValue({
      items: [
        {
          version_id: "ver-1",
          version_number: 3,
          question_count: 1,
          published_at: "2026-06-18T10:00:00Z",
        },
        {
          version_id: "ver-2",
          version_number: 2,
          question_count: 4,
          published_at: null,
        },
      ],
    });
    renderPanel();
    expect(await screen.findByText("7 validation issues found")).toBeVisible();
    expect(screen.getAllByText("missing expected answer")).toHaveLength(5);
    expect(screen.getByText("+2 more issues")).toBeInTheDocument();
    expect(await screen.findByText("v3")).toBeInTheDocument();
    expect(screen.getByText("1 case")).toBeInTheDocument();
    expect(screen.getByText("4 cases")).toBeInTheDocument();
  });

  it("hides validation output when the validation request fails", async () => {
    api.validateEvaluationDataset.mockRejectedValue(new Error("nope"));
    renderPanel();
    await waitFor(() =>
      expect(screen.queryByText("Validating dataset…")).not.toBeInTheDocument(),
    );
    expect(screen.queryByText(/validation issue/)).not.toBeInTheDocument();
  });

  it("renders badges for unknown difficulty/status and no-manage mode", async () => {
    renderPanel({
      set: makeSet({ status: "archived", description: null }),
      questions: [
        makeQuestion({
          difficulty: "brutal",
          expected_answer: null,
          tags: [],
        }),
        makeQuestion({
          evaluation_question_id: "q-2",
          question: "Second",
          difficulty: null,
        }),
      ],
      canManage: false,
      canAdmin: false,
    });
    expect(await screen.findByText("archived")).toBeInTheDocument();
    expect(screen.getByText("brutal")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Publish" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Import cases" })).toBeNull();
  });

  it("shows the empty-cases state", async () => {
    renderPanel({ questions: [] });
    expect(await screen.findByText("No cases yet")).toBeInTheDocument();
    expect(screen.getByText("Cases (0)")).toBeInTheDocument();
  });

  it("edits and saves dataset metadata, cancel restores values", async () => {
    api.updateEvaluationSet.mockResolvedValue({});
    renderPanel();
    await screen.findByText("Regression suite");
    const editButtons = screen.getAllByRole("button", { name: "Edit" });
    fireEvent.click(editButtons[0]);
    const name = screen.getByPlaceholderText("Dataset name");
    const desc = screen.getByPlaceholderText("Description (optional)");
    fireEvent.change(name, { target: { value: "Changed" } });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByText("Regression suite")).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    const name2 = screen.getByPlaceholderText("Dataset name");
    const desc2 = screen.getByPlaceholderText("Description (optional)");
    expect(name2).toHaveValue("Regression suite");
    expect(desc).not.toBe(desc2);
    fireEvent.change(name2, { target: { value: "  Renamed  " } });
    fireEvent.change(desc2, { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.updateEvaluationSet).toHaveBeenCalledWith("set-1", {
        name: "Renamed",
        description: null,
      }),
    );
    await waitFor(() => expect(callbacks.onRefreshSet).toHaveBeenCalled());
    expect(
      screen.queryByPlaceholderText("Dataset name"),
    ).not.toBeInTheDocument();
  });

  it("shows an error when saving metadata fails", async () => {
    api.updateEvaluationSet.mockRejectedValue(new Error("Rename denied"));
    renderPanel({ set: makeSet({ description: null }) });
    await screen.findByText("Regression suite");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.change(screen.getByPlaceholderText("Dataset name"), {
      target: { value: "   " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Rename denied")).toBeInTheDocument();
    expect(api.updateEvaluationSet).toHaveBeenCalledWith("set-1", {
      name: undefined,
      description: null,
    });
  });

  it("publishes, and reports publish failure", async () => {
    api.publishEvaluationSet.mockRejectedValueOnce(new Error("Publish failed"));
    api.publishEvaluationSet.mockResolvedValueOnce({});
    renderPanel();
    await screen.findByText("Regression suite");
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));
    expect(await screen.findByText("Publish failed")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(callbacks.onRefreshSet).toHaveBeenCalled());
    expect(screen.queryByText("Publish failed")).not.toBeInTheDocument();
  });

  it("disables publish for an already published dataset", async () => {
    renderPanel({ set: makeSet({ status: "published" }) });
    const btn = await screen.findByRole("button", { name: "Publish" });
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute("title", "Already published");
  });

  it("duplicates a dataset and reports the new id or the error", async () => {
    api.duplicateEvaluationSet.mockRejectedValueOnce(new Error("Dup failed"));
    api.duplicateEvaluationSet.mockResolvedValueOnce({
      evaluation_set_id: "set-2",
    });
    renderPanel();
    await screen.findByText("Regression suite");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate" }));
    expect(await screen.findByText("Dup failed")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Duplicate" }));
    await waitFor(() =>
      expect(callbacks.onSetDuplicated).toHaveBeenCalledWith("set-2"),
    );
  });

  it("deletes a dataset after confirmation, cancel backs out, error shown", async () => {
    api.deleteEvaluationSet.mockRejectedValueOnce(new Error("Delete failed"));
    api.deleteEvaluationSet.mockResolvedValueOnce({});
    renderPanel();
    await screen.findByText("Regression suite");
    fireEvent.click(screen.getByRole("button", { name: "Delete dataset" }));
    expect(screen.getByText("Delete dataset?")).toBeInTheDocument();
    const cancels = screen.getAllByRole("button", { name: "Cancel" });
    fireEvent.click(cancels[cancels.length - 1]);
    expect(screen.queryByText("Delete dataset?")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Delete dataset" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
    expect(await screen.findByText("Delete failed")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(callbacks.onSetDeleted).toHaveBeenCalled());
  });

  it("imports cases: validation, format switch, error, success with skipped", async () => {
    api.importEvaluationCases.mockRejectedValueOnce(new Error("Bad payload"));
    api.importEvaluationCases.mockResolvedValueOnce({
      imported: 3,
      skipped_duplicates: 1,
    });
    renderPanel();
    await screen.findByText("Regression suite");
    fireEvent.click(screen.getByRole("button", { name: "Import cases" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Import" }));
    expect(
      within(dialog).getByText("Import data is required."),
    ).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "csv" }));
    const textarea = within(dialog).getByRole("textbox");
    expect(textarea).toHaveAttribute(
      "placeholder",
      expect.stringContaining("question,expected_answer,difficulty"),
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "json" }));
    expect(textarea).toHaveAttribute(
      "placeholder",
      expect.stringContaining('[{"question"'),
    );
    fireEvent.click(within(dialog).getByRole("checkbox"));
    fireEvent.change(textarea, { target: { value: "[]" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Import" }));
    expect(await within(dialog).findByText("Bad payload")).toBeInTheDocument();
    expect(api.importEvaluationCases).toHaveBeenCalledWith("set-1", {
      format: "json",
      data: "[]",
      skip_duplicates: false,
    });

    fireEvent.click(within(dialog).getByRole("button", { name: "Import" }));
    expect(
      await screen.findByText("Imported 3 cases, skipped 1 duplicate."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(callbacks.onRefreshQuestions).toHaveBeenCalled();
  });

  it("reports an import without skipped duplicates and closes via backdrop", async () => {
    api.importEvaluationCases.mockResolvedValue({
      imported: 1,
      skipped_duplicates: 0,
    });
    renderPanel();
    await screen.findByText("Regression suite");
    fireEvent.click(screen.getByRole("button", { name: "Import cases" }));
    let dialog = await screen.findByRole("dialog");
    fireEvent.click(dialog);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.click(dialog.parentElement!);
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );

    fireEvent.click(screen.getByRole("button", { name: "Import cases" }));
    dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByRole("textbox"), {
      target: { value: "x" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Import" }));
    expect(await screen.findByText("Imported 1 case.")).toBeInTheDocument();
  });

  it("edits a question: required check, save success, and failure", async () => {
    api.updateEvaluationQuestion.mockRejectedValueOnce(new Error("Nope"));
    api.updateEvaluationQuestion.mockResolvedValueOnce({});
    renderPanel({ questions: [makeQuestion({ difficulty: null })] });
    await screen.findByText("What is RAG?");
    const rowEdit = screen.getAllByRole("button", { name: "Edit" })[1];
    fireEvent.click(rowEdit);
    const dialog = await screen.findByRole("dialog");
    const [qText, aText] = within(dialog).getAllByRole("textbox");
    fireEvent.change(qText, { target: { value: "  " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(
      within(dialog).getByText("Question is required."),
    ).toBeInTheDocument();

    fireEvent.change(qText, { target: { value: " New question " } });
    fireEvent.change(aText, { target: { value: "" } });
    fireEvent.change(within(dialog).getByRole("combobox"), {
      target: { value: "hard" },
    });
    const tags = within(dialog).getByLabelText("Tags (comma-separated)");
    fireEvent.change(tags, { target: { value: "x, y" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByText("Nope")).toBeInTheDocument();
    expect(api.updateEvaluationQuestion).toHaveBeenCalledWith("set-1", "q-1", {
      question: "New question",
      expected_answer: null,
      difficulty: "hard",
      tags: ["x", "y"],
    });

    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(callbacks.onRefreshQuestions).toHaveBeenCalled();
  });

  it("closes the edit dialog via cancel and backdrop", async () => {
    renderPanel();
    await screen.findByText("What is RAG?");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[1]);
    let dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[1]);
    dialog = await screen.findByRole("dialog");
    fireEvent.click(dialog.parentElement!);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("closes the import and edit dialogs with Escape", async () => {
    renderPanel();
    await screen.findByText("What is RAG?");
    fireEvent.click(screen.getByRole("button", { name: "Import cases" }));
    await screen.findByRole("dialog");
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[1]);
    await screen.findByRole("dialog");
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("deletes a question with inline confirmation and can back out", async () => {
    api.deleteEvaluationQuestion.mockResolvedValue({});
    renderPanel();
    await screen.findByText("What is RAG?");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(screen.getByText("Sure?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "No" }));
    expect(screen.queryByText("Sure?")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes" }));
    await waitFor(() =>
      expect(api.deleteEvaluationQuestion).toHaveBeenCalledWith("set-1", "q-1"),
    );
    await waitFor(() =>
      expect(callbacks.onRefreshQuestions).toHaveBeenCalled(),
    );
  });
});
