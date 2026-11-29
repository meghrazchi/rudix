import { fireEvent, screen, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { describe, expect, it, vi } from "vitest";

import {
  EvaluationSetsSection,
  type AddQuestionDraft,
  type DatasetQuestionFilters,
} from "@/components/evaluations/evaluation-sets-section";
import { renderWithProviders } from "@/test/render";

function evalSet(id: string, overrides: Record<string, unknown> = {}) {
  return {
    evaluation_set_id: id,
    name: `Set ${id}`,
    description: `Description ${id}`,
    question_count: 3,
    status: "active",
    version: 1,
    scope: {},
    created_at: "2026-05-01T00:00:00Z",
    updated_at: "2026-05-02T00:00:00Z",
    ...overrides,
  };
}

function question(id: string, overrides: Record<string, unknown> = {}) {
  return {
    evaluation_question_id: id,
    evaluation_set_id: "s1",
    question: `Question ${id}`,
    expected_answer: `Answer ${id}`,
    expected_page_number: 4,
    tags: ["alpha", "beta"],
    created_at: "2026-05-01T00:00:00Z",
    ...overrides,
  };
}

const DRAFT: AddQuestionDraft = {
  question: "",
  expectedAnswer: "",
  expectedPage: "",
  tags: "",
};
const FILTERS: DatasetQuestionFilters = { query: "", sortBy: "created_desc" };

type SectionProps = ComponentProps<typeof EvaluationSetsSection>;

function props(overrides: Record<string, unknown> = {}) {
  return {
    sets: [evalSet("s1"), evalSet("s2", { description: null })],
    selectedSetId: "s1",
    onSelectSet: vi.fn(),
    isSetsLoading: false,
    setsError: null,
    onRetrySets: vi.fn(),
    setSearch: "",
    onSetSearchChange: vi.fn(),
    questions: [question("a"), question("b")],
    isQuestionsLoading: false,
    questionsError: null,
    onRetryQuestions: vi.fn(),
    questionFilters: FILTERS,
    onQuestionFiltersChange: vi.fn(),
    canManageQuestions: true,
    addQuestionDraft: DRAFT,
    onAddQuestionDraftChange: vi.fn(),
    onAddQuestion: vi.fn(),
    addQuestionError: null,
    isAddingQuestion: false,
    ...overrides,
  };
}

function render(overrides: Record<string, unknown> = {}) {
  const p = props(overrides);
  renderWithProviders(
    <EvaluationSetsSection {...(p as unknown as SectionProps)} />,
  );
  return p;
}

describe("EvaluationSetsSection datasets column", () => {
  it("lists datasets, highlights the selection and selects on click", () => {
    const p = render();
    expect(screen.getByText("Description s1")).toBeInTheDocument();
    expect(screen.getByText("No description")).toBeInTheDocument();
    expect(screen.getAllByText(/3 questions • updated/)).toHaveLength(2);
    expect(screen.getByText("Set s1").closest("button")?.className).toContain(
      "3525cd",
    );
    fireEvent.click(screen.getByText("Set s2"));
    expect(p.onSelectSet).toHaveBeenCalledWith("s2");
    fireEvent.change(screen.getByLabelText("Search datasets"), {
      target: { value: "des" },
    });
    expect(p.onSetSearchChange).toHaveBeenCalledWith("des");
  });

  it("filters datasets by name or description and shows no-match text", () => {
    render({ setSearch: " description s2 " });
    expect(screen.queryByText("Set s1")).not.toBeInTheDocument();
    // description null counts as empty text: no match for s2
    expect(screen.getByText("No datasets found.")).toBeInTheDocument();
  });

  it("matches datasets by name", () => {
    render({ setSearch: "SET S2" });
    expect(screen.getByText("Set s2")).toBeInTheDocument();
    expect(screen.queryByText("Set s1")).not.toBeInTheDocument();
  });

  it("shows loading and error (with retry) states", () => {
    const loading = render({ isSetsLoading: true });
    expect(screen.getByText("Loading evaluation datasets...")).toBeVisible();
    expect(loading.onRetrySets).not.toHaveBeenCalled();
  });

  it("retries a failed dataset load", () => {
    const p = render({ setsError: new Error("sets down") });
    expect(screen.getByText("sets down")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Retry" })[0]);
    expect(p.onRetrySets).toHaveBeenCalledTimes(1);
  });
});

describe("EvaluationSetsSection test cases column", () => {
  it("prompts to select a dataset when none is selected", () => {
    render({ selectedSetId: null });
    expect(
      screen.getByText("Select a dataset to inspect test cases."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Add test case")).not.toBeInTheDocument();
  });

  it("renders the table, filters and sort changes", () => {
    const p = render({
      questions: [
        question("a", {
          expected_answer: null,
          expected_page_number: null,
          tags: [],
        }),
        question("b"),
      ],
    });
    const table = screen.getByRole("table");
    expect(within(table).getByText("Unavailable")).toBeInTheDocument();
    expect(within(table).getAllByText("-")).toHaveLength(2);
    expect(within(table).getByText("alpha, beta")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search test cases"), {
      target: { value: "x" },
    });
    expect(p.onQuestionFiltersChange).toHaveBeenLastCalledWith({
      ...FILTERS,
      query: "x",
    });
    fireEvent.change(screen.getByLabelText("Sort"), {
      target: { value: "question_asc" },
    });
    expect(p.onQuestionFiltersChange).toHaveBeenLastCalledWith({
      ...FILTERS,
      sortBy: "question_asc",
    });
  });

  it("filters questions by question, answer and tag text", () => {
    const questions = [
      question("a", {
        question: "Alpha?",
        expected_answer: "one",
        tags: ["x"],
      }),
      question("b", { question: "Beta?", expected_answer: null, tags: null }),
      question("c", {
        question: "Gamma?",
        expected_answer: "needle",
        tags: [],
      }),
      question("d", {
        question: "Delta?",
        expected_answer: "two",
        tags: ["NEEDLE"],
      }),
    ];
    render({
      questions,
      questionFilters: { query: " needle ", sortBy: "created_desc" },
    });
    const table = screen.getByRole("table");
    expect(within(table).getByText("Gamma?")).toBeInTheDocument();
    expect(within(table).getByText("Delta?")).toBeInTheDocument();
    expect(within(table).queryByText("Alpha?")).not.toBeInTheDocument();
    expect(within(table).queryByText("Beta?")).not.toBeInTheDocument();
  });

  it("tolerates questions without tags and an empty-text answer match", () => {
    render({
      questions: [question("a", { tags: null, expected_answer: null })],
      questionFilters: { query: "question", sortBy: "created_desc" },
    });
    expect(screen.getByText("Question a")).toBeInTheDocument();
  });

  it.each([
    ["created_desc", ["New", "Mid", "Old"]],
    ["created_asc", ["Old", "Mid", "New"]],
    ["question_asc", ["Mid", "New", "Old"]],
  ] as const)("sorts by %s", (sortBy, expected) => {
    render({
      questions: [
        question("1", { question: "Old", created_at: "2026-01-01T00:00:00Z" }),
        question("2", { question: "New", created_at: "2026-03-01T00:00:00Z" }),
        question("3", { question: "Mid", created_at: "2026-02-01T00:00:00Z" }),
      ],
      questionFilters: { query: "", sortBy },
    });
    const rows = within(screen.getByRole("table")).getAllByRole("row").slice(1);
    expect(
      rows.map((r) => within(r).getAllByRole("cell")[0].textContent),
    ).toEqual(expected);
  });

  it("shows loading, error with retry and empty states for questions", () => {
    const loading = render({ isQuestionsLoading: true });
    expect(screen.getByText("Loading test cases...")).toBeVisible();
    expect(loading.onRetryQuestions).not.toHaveBeenCalled();
  });

  it("retries failed question loads", () => {
    const p = render({ questionsError: new Error("cases down") });
    expect(screen.getByText("cases down")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Retry" })[0]);
    expect(p.onRetryQuestions).toHaveBeenCalledTimes(1);
  });

  it("shows the empty state when no question matches", () => {
    render({ questions: [] });
    expect(
      screen.getByText("No test cases match current filters."),
    ).toBeInTheDocument();
  });
});

describe("EvaluationSetsSection add form", () => {
  it("shows the read-only notice without manage rights", () => {
    render({ canManageQuestions: false });
    expect(screen.getByText(/only owner\/admin can add/)).toBeInTheDocument();
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
  });

  it("updates each draft field and submits", () => {
    const draft = {
      question: "Q",
      expectedAnswer: "A",
      expectedPage: "2",
      tags: "t",
    };
    const p = render({ addQuestionDraft: draft, addQuestionError: "Bad page" });
    expect(screen.getByText("Bad page")).toBeInTheDocument();
    fireEvent.change(
      screen.getByPlaceholderText("What is the data retention policy?"),
      { target: { value: "New Q" } },
    );
    expect(p.onAddQuestionDraftChange).toHaveBeenLastCalledWith({
      ...draft,
      question: "New Q",
    });
    fireEvent.change(screen.getByPlaceholderText("Optional expected answer"), {
      target: { value: "New A" },
    });
    expect(p.onAddQuestionDraftChange).toHaveBeenLastCalledWith({
      ...draft,
      expectedAnswer: "New A",
    });
    fireEvent.change(screen.getByPlaceholderText("Optional"), {
      target: { value: "9" },
    });
    expect(p.onAddQuestionDraftChange).toHaveBeenLastCalledWith({
      ...draft,
      expectedPage: "9",
    });
    fireEvent.change(screen.getByPlaceholderText("compliance, retention"), {
      target: { value: "x,y" },
    });
    expect(p.onAddQuestionDraftChange).toHaveBeenLastCalledWith({
      ...draft,
      tags: "x,y",
    });
    fireEvent.click(screen.getByRole("button", { name: "Add test case" }));
    expect(p.onAddQuestion).toHaveBeenCalledTimes(1);
  });

  it("disables the button while adding", () => {
    render({ isAddingQuestion: true });
    expect(screen.getByRole("button", { name: "Adding..." })).toBeDisabled();
  });
});
