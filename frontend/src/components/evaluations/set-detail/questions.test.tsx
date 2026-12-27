import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { QuestionsTab } from "@/components/evaluations/set-detail/QuestionsTab";
import { formatOf } from "@/components/evaluations/set-detail/ImportDialog";
import { loadQuestions } from "@/components/evaluations/set-detail/use-questions";
import type { AppRole } from "@/lib/auth-session";
import { page, question } from "@/test/evaluations";
import { apiFailure, createFakeApi, type FakeCall } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction } from "@/test/row-menu";
import { testSession } from "@/test/session";

const api = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: api.request,
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));

const fake = createFakeApi();
const BASE = "/evaluation-sets/set-1";
const FULL = question({
  evaluation_question_id: "q-2",
  question: "Who signs?",
  expected_answer: null,
  expected_document_id: "d1",
  expected_page_number: 4,
  difficulty: "hard",
  tags: ["law", "hr"],
  expected_behavior: "refuse",
  question_language: "de",
});

beforeEach(() => {
  fake.reset();
  api.request.mockImplementation(fake.request);
  setAddress("/evaluations/sets/set-1");
  fake.reply({
    [`${BASE}/questions`]: page([question(), FULL]),
    [`${BASE}/validate`]: { issue_count: 0, issues: [] },
    "/documents/d1": { document_id: "d1", filename: "contract.pdf" },
  });
});

const show = (role: AppRole = "admin") =>
  renderWithProviders(<QuestionsTab setId="set-1" setName="Policies" />, {
    session: testSession(role),
  });
const loaded = () => screen.findByText("Who signs?");
const fill = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));

describe("questions of a set", () => {
  it("lists them with answer, difficulty and tags", async () => {
    show("viewer");
    await loaded();
    expect(screen.getByText("30 days")).toBeInTheDocument();
    expect(screen.getByText("Not given")).toBeInTheDocument();
    expect(screen.getByText("law, hr")).toBeInTheDocument();
    // People who only read cannot change or open the form.
    expect(screen.queryByRole("button", { name: "Add question" })).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Delete question" }),
    ).toBeNull();
    expect(fake.callsTo(`${BASE}/validate`)).toHaveLength(0);
  });

  it("finds questions by text, answer and tag, and by difficulty", async () => {
    show();
    await loaded();
    fireEvent.click(
      within(screen.getByRole("columnheader", { name: "Question" })).getByRole(
        "button",
      ),
    );
    fill("Search questions", "30 DAYS");
    expect(screen.queryByText("Who signs?")).toBeNull();
    expect(currentAddress()).toContain("q=30+DAYS");
    fill("Search questions", "");
    fireEvent.change(screen.getByRole("combobox", { name: "Difficulty" }), {
      target: { value: "hard" },
    });
    await waitFor(() =>
      expect(screen.queryByText("How many days off?")).toBeNull(),
    );
    expect(currentAddress()).toContain("level=hard");
  });

  it("reads every page of a large set", async () => {
    fake.reply({
      [`${BASE}/questions`]: ({ query }: FakeCall) =>
        query.offset === "2" ? page([], 9) : page([question(), FULL], 9),
    });
    expect(await loadQuestions("set-1")).toHaveLength(2);
  });

  it("explains an empty set and offers a second try after an error", async () => {
    fake.reply({ [`${BASE}/questions`]: apiFailure(500) });
    show("member");
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ [`${BASE}/questions`]: page([]) });
    fireEvent.click(retry);
    expect(await screen.findByText("No questions yet")).toBeInTheDocument();
  });

  it("deletes after asking, and says why it could not", async () => {
    fake.reply({ [`DELETE ${BASE}/questions/q-1`]: apiFailure(500, "Busy") });
    show();
    await loaded();
    fireEvent.click(
      screen.getAllByRole("button", { name: "Delete question" })[0],
    );
    const dialog = await screen.findByRole("dialog");
    const confirm = () =>
      fireEvent.click(
        within(dialog).getByRole("button", { name: "Delete question" }),
      );
    confirm();
    expect(await within(dialog).findByText("Busy")).toBeInTheDocument();
    fake.reply({ [`DELETE ${BASE}/questions/q-1`]: null });
    confirm();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

describe("one question", () => {
  it("adds one with only what was filled in", async () => {
    fake.reply({ [`POST ${BASE}/questions`]: question() });
    show();
    await loaded();
    press("Add question");
    const drawer = await screen.findByRole("dialog");
    const save = () =>
      fireEvent.click(
        within(drawer).getByRole("button", { name: "Add question" }),
      );
    save();
    expect(await screen.findByText("Enter the question.")).toBeInTheDocument();
    fill("Question", "Why?");
    fill("Page", "x");
    save();
    expect(
      await screen.findByText("Enter a page number such as 4."),
    ).toBeInTheDocument();
    fill("Page", "");
    save();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(fake.callsTo(`${BASE}/questions`, "POST")[0].json).toEqual({
      question: "Why?",
      tags: [],
    });
  });

  it("adds one with every detail", async () => {
    fake.reply({
      [`POST ${BASE}/questions`]: question(),
      "/documents": {
        items: [{ document_id: "d2", filename: "trips.pdf" }],
        total: 1,
      },
    });
    show("member");
    await loaded();
    press("Add question");
    const drawer = await screen.findByRole("dialog");
    fill("Question", "Why?");
    fill("Right answer", "Because");
    fill("Page", "7");
    fill("Document with the answer", "trips");
    fireEvent.click(await screen.findByRole("checkbox", { name: "trips.pdf" }));
    fireEvent.click(screen.getByText("More details"));
    await screen.findByLabelText("Tags");
    fill("Tags", "a, b, a,");
    fill("Expected reaction", "answer");
    fireEvent.change(
      screen.getByLabelText("Difficulty", { selector: "[name=difficulty]" }),
      { target: { value: "easy" } },
    );
    fill("Language of the question", "en");
    fill("Language of the answer", "de");
    fill("Language of the document", "fr");
    fireEvent.click(
      within(drawer).getByRole("button", { name: "Add question" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(fake.callsTo(`${BASE}/questions`, "POST")[0].json).toEqual({
      question: "Why?",
      tags: ["a", "b"],
      expected_answer: "Because",
      expected_document_id: "d2",
      expected_page_number: 7,
      expected_behavior: "answer",
      difficulty: "easy",
      question_language: "en",
      expected_answer_language: "de",
      source_language: "fr",
    });
  });

  it("changes one, shows its document by name and says why it failed", async () => {
    fake.reply({ [`PATCH ${BASE}/questions/q-2`]: apiFailure(500, "Busy") });
    show();
    fireEvent.click(await loaded());
    expect(await screen.findByText("contract.pdf")).toBeInTheDocument();
    fireEvent.click(screen.getByText("More details"));
    const level = await screen.findByLabelText("Difficulty", {
      selector: "[name=difficulty]",
    });
    // The server cannot remove a value, so "Not set" is not offered.
    expect(within(level).queryByText("Not set")).toBeNull();
    press("Remove contract.pdf");
    press("Save");
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    expect(fake.callsTo(`${BASE}/questions/q-2`, "PATCH")[0].json).toEqual({
      question: "Who signs?",
      tags: ["law", "hr"],
      expected_answer: "",
      expected_document_id: "",
      expected_page_number: 4,
      expected_behavior: "refuse",
      difficulty: "hard",
      question_language: "de",
    });
    press("Cancel");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("names a document that cannot be opened as such", async () => {
    fake.reply({ "/documents/d1": apiFailure(404) });
    show();
    fireEvent.click(await loaded());
    expect(
      await screen.findByText("A document you cannot open"),
    ).toBeInTheDocument();
  });

  it("can be closed while the document is loading", async () => {
    fake.reply({ "/documents/d1": () => new Promise(() => {}) });
    show();
    fireEvent.click(await loaded());
    fireEvent.click(await screen.findByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

describe("import", () => {
  const IMPORT = `POST ${BASE}/import`;
  const open = async () => {
    show();
    await loaded();
    await chooseRowAction("Import from a file", "Policies");
    await screen.findByLabelText("Or paste the questions");
  };

  it("recognizes the format", () => {
    expect([formatOf(' [{"question":1}]'), formatOf("question\nWhy?")]).toEqual(
      ["json", "csv"],
    );
  });

  it("reads a file and says what was left out", async () => {
    fake.reply({
      [IMPORT]: {
        imported: 2,
        skipped_duplicates: 1,
        validation_errors: ["Row 4: question is missing"],
      },
    });
    await open();
    const file = screen.getByLabelText("File (CSV or JSON)");
    fireEvent.change(file, { target: { files: [] } });
    expect(screen.getByRole("button", { name: "Import" })).toBeDisabled();
    const text = "question\nWhy?";
    const upload = Object.assign(new File([text], "a.csv"), {
      text: async () => text,
    });
    await act(async () => {
      fireEvent.change(file, { target: { files: [upload] } });
    });
    fireEvent.click(
      screen.getByLabelText("Leave out questions that are already in the set"),
    );
    press("Import");
    expect(await screen.findByText("2 questions added.")).toBeInTheDocument();
    expect(
      screen.getByText("1 question was already there."),
    ).toBeInTheDocument();
    expect(screen.getByText("Row 4: question is missing")).toBeInTheDocument();
    expect(fake.callsTo(`${BASE}/import`, "POST")[0].json).toEqual({
      format: "csv",
      data: text,
      skip_duplicates: false,
    });
    press("Done");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("says only what was added when nothing was left out", async () => {
    fake.reply({
      [IMPORT]: { imported: 1, skipped_duplicates: 0, validation_errors: [] },
    });
    await open();
    fill("Or paste the questions", "question\nWhy?");
    press("Import");
    expect(await screen.findByText("1 question added.")).toBeInTheDocument();
    expect(screen.queryByText(/already there/)).toBeNull();
  });

  it("refuses too much text, says why it failed, and can be closed", async () => {
    fake.reply({ [IMPORT]: apiFailure(400, "Wrong file") });
    await open();
    fill("Or paste the questions", "x".repeat(2_000_001));
    expect(
      screen.getByText("This is too much for one import. Split the file."),
    ).toBeInTheDocument();
    fill("Or paste the questions", "x");
    press("Import");
    expect(await screen.findByText("Wrong file")).toBeInTheDocument();
    press("Cancel");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

describe("questions from chat feedback", () => {
  const FEEDBACK = "/feedback-review";
  const item = (id: string, patch: object = {}) => ({
    review_item_id: id,
    feedback: {
      feedback_id: id,
      question_text: `Question ${id}`,
      comment: null,
      converted_to_eval_question_id: null,
      ...patch,
    },
  });
  const open = async (items: unknown[], total = items.length) => {
    fake.reply({ [FEEDBACK]: { items, total } });
    show();
    await loaded();
    await chooseRowAction("Add from chat feedback", "Policies");
  };

  it("adds the chosen ones, without those already in a set", async () => {
    fake.reply({
      "POST /evaluation-sets/from-feedback": { created: 1, skipped: 1 },
    });
    await open(
      [
        item("a", { comment: "Wrong page" }),
        item("b"),
        item("c", { converted_to_eval_question_id: "q" }),
        item("d", { question_text: null }),
        { review_item_id: "e", feedback: null },
      ],
      500,
    );
    const first = await screen.findByLabelText("Question a");
    expect(screen.queryByLabelText("Question c")).toBeNull();
    expect(screen.getByText("Wrong page")).toBeInTheDocument();
    expect(screen.getByText(/The newest \d+ are listed/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add" })).toBeDisabled();
    fireEvent.click(first);
    fireEvent.click(screen.getByLabelText("Question b"));
    fireEvent.click(first);
    press("Add 1 question");
    expect(
      await screen.findByText("1 question added. 1 was already there."),
    ).toBeInTheDocument();
    expect(
      fake.callsTo("/evaluation-sets/from-feedback", "POST")[0].json,
    ).toEqual({ evaluation_set_id: "set-1", feedback_ids: ["b"] });
    fireEvent.click(screen.getByRole("button", { name: /dismiss|close/i }));
    expect(screen.queryByText(/question added/)).toBeNull();
  });

  it("says only what was added, or why it failed", async () => {
    fake.reply({
      "POST /evaluation-sets/from-feedback": apiFailure(500, "Busy"),
    });
    await open([item("a")]);
    fireEvent.click(await screen.findByLabelText("Question a"));
    press("Add 1 question");
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    fake.reply({
      "POST /evaluation-sets/from-feedback": { created: 1, skipped: 0 },
    });
    press("Add 1 question");
    expect(await screen.findByText("1 question added.")).toBeInTheDocument();
  });

  it("says when there is none, after a second try", async () => {
    fake.reply({ [FEEDBACK]: apiFailure(500) });
    show();
    await loaded();
    await chooseRowAction("Add from chat feedback", "Policies");
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ [FEEDBACK]: { items: [], total: 0 } });
    fireEvent.click(retry);
    expect(
      await screen.findByText("No badly rated answers"),
    ).toBeInTheDocument();
    press("Cancel");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

describe("state of the questions", () => {
  it("lists what needs attention, languages and versions", async () => {
    fake.reply({
      [`${BASE}/validate`]: {
        issue_count: 2,
        issues: [
          { issue_type: "duplicate", question_preview: "Who signs twice?" },
          { issue_type: "empty_dataset", question_preview: null },
        ],
      },
      [`${BASE}/language-coverage`]: {
        items: [
          {
            language: "de",
            question_count: 1,
            has_expected_answer_count: 1,
            has_insufficient_coverage: true,
          },
          {
            language: "nl",
            question_count: 9,
            has_expected_answer_count: 8,
            has_insufficient_coverage: false,
          },
        ],
        unlabelled_count: 3,
      },
      [`${BASE}/versions`]: {
        items: [
          {
            version_id: "v1",
            version_number: 7,
            question_count: 12,
            created_at: "2026-12-01T00:00:00Z",
            published_at: null,
          },
        ],
      },
    });
    show();
    expect(
      await screen.findByText("2 questions need attention."),
    ).toBeInTheDocument();
    expect(screen.getByText("Who signs twice?")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Languages"));
    expect(await screen.findByText("Too few")).toBeInTheDocument();
    expect(screen.getByText("German")).toBeInTheDocument();
    expect(screen.getByText("nl")).toBeInTheDocument();
    expect(
      screen.getByText("3 questions have no language."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByText("Published versions"));
    expect(await screen.findByText("12")).toBeInTheDocument();
  });

  it("offers a second try for each part that did not load", async () => {
    fake.reply({ [`${BASE}/validate`]: apiFailure(500) });
    show();
    expect(
      await screen.findByText(
        "The questions could not be checked for problems.",
      ),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByText("Languages"));
    let retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({
      [`${BASE}/language-coverage`]: { items: [], unlabelled_count: 0 },
    });
    fireEvent.click(retry);
    expect(
      await screen.findByText("No question has a language yet"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByText("Published versions"));
    retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ [`${BASE}/versions`]: { items: [] } });
    fireEvent.click(retry);
    expect(await screen.findByText("Not published yet")).toBeInTheDocument();
  });
});
