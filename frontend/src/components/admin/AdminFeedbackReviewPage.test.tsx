import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminFeedbackReviewPage } from "@/components/admin/AdminFeedbackReviewPage";
import type { AppRole } from "@/lib/auth-session";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));

const LIST = "/feedback-review";
const METRICS = "/feedback-review/metrics";
const REDACT = "POST /feedback-review/feedback/f1/redact";

const feedback = (over: Record<string, unknown> = {}) => ({
  feedback_id: "f1",
  message_id: "m1",
  submitter_user_id: "u1",
  rating: "down",
  reason: "missing_document",
  category: "missing_source",
  comment: "Policy is missing",
  question_text: "How long is parental leave?",
  answer_text: "Not described",
  citations: [{}, {}],
  model_name: "model-a",
  llm_provider: "provider-a",
  confidence_score: 0.42,
  trace_id: "trace-1",
  redacted_at: null,
  converted_to_eval_question_id: null,
  submitted_at: "2026-12-23T10:00:00Z",
  ...over,
});
const item = (over: Record<string, unknown> = {}) => ({
  review_id: "r1",
  feedback_id: "f1",
  status: "needs_document",
  severity: "high",
  reviewer_id: null,
  reviewer_notes: null,
  linked_eval_question_id: null,
  linked_document_id: null,
  resolved_at: null,
  created_at: "2026-12-20T10:00:00Z",
  feedback: feedback(),
  message: null,
  ...over,
});

function render(role: AppRole = "admin") {
  return renderWithProviders(<AdminFeedbackReviewPage />, {
    session: testSession(role),
  });
}
async function open(name = "How long is parental leave?") {
  fireEvent.click(await screen.findByRole("button", { name }));
  return screen.findByRole("dialog", { name: "Feedback on an answer" });
}
const set = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));

beforeEach(() => {
  setAddress("/admin/feedback");
  vi.useFakeTimers({
    now: new Date("2026-12-25T10:00:00Z"),
    toFake: ["Date"],
  });
  vi.stubEnv("NEXT_PUBLIC_TEAM_MEMBERS_LIST_URL", "/team/members");
  api.current = createFakeApi();
  api.current.reply({
    "/documents": {
      items: [{ document_id: "d1", filename: "Policy.pdf" }],
    },
    [LIST]: {
      items: [
        item(),
        item({
          review_id: "r2",
          status: "fixed",
          severity: "low",
          reviewer_id: "gone-user-id",
          reviewer_notes: "Done",
          linked_eval_question_id: "q9",
          linked_document_id: "d9",
          resolved_at: "2026-12-22T10:00:00Z",
          feedback: null,
          message: {
            content_preview: "The office opens at eight",
            confidence_score: 0.9,
            model_name: "model-b",
            latency_ms: 1500,
          },
        }),
        item({
          review_id: "r3",
          status: "new",
          severity: "medium",
          feedback: feedback({
            rating: "up",
            question_text: "Is lunch free?",
            answer_text: null,
            confidence_score: null,
            model_name: null,
          }),
        }),
      ],
      total: 45,
    },
    [METRICS]: {
      total_feedback: 45,
      categories: [
        { category: "uncategorized", count: 30 },
        { category: "missing_source", count: 9 },
      ],
    },
    "/team/members": { items: [{ user_id: "u1", name: "Dana Ortiz" }] },
  });
});

describe("feedback", () => {
  it("lists ratings with their problem, status and age", async () => {
    render();
    expect(
      await screen.findByRole("row", { name: /parental leave/ }),
    ).toHaveTextContent(
      "How long is parental leave?Not helpfulMissing sourceHighDocument needs an update2 days ago",
    );
    expect(screen.getByRole("row", { name: /office opens/ })).toHaveTextContent(
      "The office opens at eight--LowSolved5 days ago",
    );
    expect(
      await screen.findByText(
        "45 ratings in the last 30 days. Most common problem: Missing source (9).",
      ),
    ).toBeInTheDocument();
  });

  it("filters by status and rating, and pages", async () => {
    render();
    const last = () => api.current.callsTo(LIST).at(-1)?.query;
    await screen.findByRole("row", { name: /parental leave/ });
    press("Next page");
    await waitFor(() => expect(last()?.offset).toBe("20"));
    set("Status", "new");
    await waitFor(() =>
      expect(last()).toEqual({ status: "new", limit: "20", offset: "0" }),
    );
    set("Rating", "up");
    await waitFor(() => expect(last()?.rating).toBe("up"));
  });

  it("keeps the less used filters in a dialog", async () => {
    render();
    fireEvent.click(
      await screen.findByRole("button", { name: "More filters" }),
    );
    press("Cancel");
    expect(screen.queryByRole("dialog")).toBeNull();
    press("More filters");
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    press("More filters");
    set("Severity", "high");
    set("Problem", "wrong_answer");
    set("Reason", "other");
    set("Confidence from (%)", "10");
    set("Model", " model-a ");
    const which = () => screen.getByRole("combobox", { name: "Document" });
    fireEvent.focus(which());
    fireEvent.mouseDown(
      await screen.findByRole("option", { name: "Policy.pdf" }),
    );
    press("Apply");
    await waitFor(() =>
      expect(api.current.callsTo(LIST).at(-1)?.query).toEqual({
        severity: "high",
        category: "wrong_answer",
        reason: "other",
        confidence_min: "0.1",
        model: "model-a",
        document: "d1",
        limit: "20",
        offset: "0",
      }),
    );
    press("More filters (6)");
    expect(screen.getByLabelText("Confidence from (%)")).toHaveValue(10);
    expect(screen.getByLabelText("Model")).toHaveValue("model-a");
    expect(which()).toHaveValue("Policy.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Clear selection" }));
    press("Apply");
    await screen.findByRole("button", { name: "More filters (5)" });
    press("More filters (5)");
    expect(which()).toHaveValue("");
  });

  it("opens with the filters of a link, without values that make no sense", async () => {
    setAddress(
      "/admin/feedback?status=new&rating=down&document_id=d9&confidence_min=0.2&confidence_max=7",
    );
    render();
    await screen.findByRole("button", { name: "More filters (2)" });
    expect(api.current.callsTo(LIST).at(-1)?.query).toEqual({
      status: "new",
      rating: "down",
      document: "d9",
      confidence_min: "0.2",
      limit: "20",
      offset: "0",
    });
    press("More filters (2)");
    expect(screen.getByRole("combobox", { name: "Document" })).toHaveValue(
      "d9",
    );
  });

  it("forgets a document that was picked but not applied", async () => {
    setAddress("/admin/feedback?confidence_max=0.4");
    render();
    const more = await screen.findByRole("button", {
      name: "More filters (1)",
    });
    expect(api.current.callsTo(LIST).at(-1)?.query).toMatchObject({
      confidence_max: "0.4",
    });
    fireEvent.click(more);
    const which = () => screen.getByRole("combobox", { name: "Document" });
    fireEvent.focus(which());
    fireEvent.mouseDown(
      await screen.findByRole("option", { name: "Policy.pdf" }),
    );
    press("Cancel");
    fireEvent.click(more);
    expect(which()).toHaveValue("");
  });

  it("shows the question, the answer and the details", async () => {
    render();
    const drawer = await open();
    expect(
      await within(drawer).findByText("Dana Ortiz", { selector: "dd" }),
    ).toBeInTheDocument();
    for (const text of [
      "Not described",
      "Policy is missing",
      "Relevant document not used",
      "42%",
      "model-a",
      "provider-a",
      "trace-1",
    ]) {
      expect(within(drawer).getByText(text)).toBeInTheDocument();
    }
  });

  it("saves status, severity, person, notes and links", async () => {
    api.current.reply({ [`PATCH ${LIST}/r1`]: apiFailure(500, "Not saved") });
    render();
    await open();
    await screen.findByRole("option", { name: "Dana Ortiz" });
    set("Assigned to", "u1");
    const drawer = within(screen.getByRole("dialog"));
    fireEvent.change(drawer.getByLabelText("Status"), {
      target: { value: "resolved" },
    });
    set("Severity", "low");
    set("Notes", " Fixed ");
    const which = () => screen.getByRole("combobox", { name: "Document" });
    fireEvent.focus(which());
    fireEvent.mouseDown(
      await screen.findByRole("option", { name: "Policy.pdf" }),
    );
    expect(which()).toHaveValue("Policy.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Clear selection" }));
    expect(which()).toHaveValue("");
    fireEvent.focus(which());
    fireEvent.mouseDown(
      await screen.findByRole("option", { name: "Policy.pdf" }),
    );
    press("Save");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    api.current.reply({ [`PATCH ${LIST}/r1`]: item() });
    press("Save");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.current.callsTo(`${LIST}/r1`, "PATCH")[1].json).toEqual({
      status: "resolved",
      severity: "low",
      reviewer_notes: "Fixed",
      reviewer_id: "u1",
      linked_eval_question_id: null,
      linked_document_id: "d1",
    });
  });

  it("keeps what an entry without feedback already has", async () => {
    render();
    const drawer = await open("The office opens at eight");
    expect(within(drawer).getByLabelText("Status")).toHaveValue("resolved");
    expect(within(drawer).getByLabelText("Assigned to")).toHaveValue(
      "gone-user-id",
    );
    expect(within(drawer).getByLabelText("Notes")).toHaveValue("Done");
    expect(within(drawer).getByText("90%")).toBeInTheDocument();
    expect(within(drawer).getByText("Dec 22")).toBeInTheDocument();
    expect(
      within(drawer).queryByRole("button", { name: "Remove texts" }),
    ).toBeNull();
    press("Cancel");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes, saves empty fields as nothing, and shows a dash", async () => {
    api.current.reply({ [`PATCH ${LIST}/r3`]: item() });
    render();
    const drawer = await open("Is lunch free?");
    expect(within(drawer).getByText("Helpful")).toBeInTheDocument();
    expect(within(drawer).getByText("-")).toBeInTheDocument();
    expect(within(drawer).queryByText("Answer")).toBeNull();
    press("Save");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.current.callsTo(`${LIST}/r3`, "PATCH")[0].json).toMatchObject({
      status: "new",
      reviewer_id: null,
    });
  });

  it("removes the texts after a confirmation", async () => {
    api.current.reply({ [REDACT]: apiFailure(500, "Not removed") });
    render();
    await open();
    press("Remove texts");
    const confirm = () =>
      within(
        screen.getByRole("dialog", {
          name: "Remove the texts of this feedback?",
        }),
      );
    fireEvent.click(confirm().getByRole("button", { name: "Cancel" }));
    press("Remove texts");
    fireEvent.click(confirm().getByRole("button", { name: "Remove texts" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    api.current.reply({
      [REDACT]: item({
        feedback: feedback({
          redacted_at: "2026-12-25T10:00:00Z",
          question_text: null,
          answer_text: null,
          comment: null,
          rating: "up",
          category: null,
          reason: "too long",
        }),
      }),
    });
    press("Remove texts");
    fireEvent.click(confirm().getByRole("button", { name: "Remove texts" }));
    expect(
      await screen.findByText(
        "The question and answer were removed from this feedback.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove texts" })).toBeNull();
    expect(screen.getByText("too long")).toBeInTheDocument();
  });

  it("adds the question to a set of test questions", async () => {
    const CONVERT = `POST ${LIST}/r1/convert-to-eval`;
    api.current.reply({
      "/evaluation-sets": {
        items: [{ evaluation_set_id: "s1", name: "Core questions" }],
      },
      [CONVERT]: apiFailure(500, "Not added"),
    });
    render();
    await open();
    press("Add as test question");
    press("Cancel");

    press("Add as test question");
    await screen.findByRole("option", { name: "Core questions" });
    expect(screen.getByRole("button", { name: "Add" })).toBeDisabled();
    set("Set of test questions", "s1");
    set("Difficulty", "hard");
    press("Add");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    api.current.reply({ [CONVERT]: {} });
    set("Notes (optional)", " Important ");
    press("Add");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(
      api.current
        .callsTo(`${LIST}/r1/convert-to-eval`, "POST")
        .map((call) => call.json),
    ).toEqual([
      {
        evaluation_set_id: "s1",
        default_difficulty: "hard",
        reviewer_notes: null,
      },
      {
        evaluation_set_id: "s1",
        default_difficulty: "hard",
        reviewer_notes: "Important",
      },
    ]);
  });

  it("offers a verified answer, and no second test question", async () => {
    api.current.reply({
      [LIST]: {
        items: [
          item({
            feedback: feedback({
              converted_to_eval_question_id: "q1",
              question_text: null,
            }),
          }),
        ],
        total: 1,
      },
    });
    render();
    await open("No text");
    expect(
      screen.queryByRole("button", { name: "Add as test question" }),
    ).toBeNull();
    press("Save as verified answer");
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: /Cancel/ }));
    expect(
      await screen.findByRole("dialog", { name: "Feedback on an answer" }),
    ).toBeInTheDocument();
  });

  it("downloads what is filtered", async () => {
    vi.stubGlobal(
      "URL",
      Object.assign(URL, {
        createObjectURL: () => "blob:x",
        revokeObjectURL: vi.fn(),
      }),
    );
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    api.current.reply({ [`${LIST}/export`]: new Blob(["x"]) });
    render();
    await screen.findByRole("row", { name: /parental leave/ });
    set("Status", "new");
    press("Download");
    press("As a table (CSV)");
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(api.current.callsTo(`${LIST}/export`)[0].query).toEqual({
      status: "new",
    });
  });

  it("lets reviewers in, without the figures for admins", async () => {
    render("reviewer");
    await screen.findByRole("row", { name: /parental leave/ });
    expect(api.current.callsTo(METRICS)).toHaveLength(0);
  });

  it("explains an empty list, a failure and a refusal", async () => {
    api.current.reply({
      [LIST]: { items: [], total: 0 },
      [METRICS]: { total_feedback: 0, categories: [] },
    });
    const empty = render();
    expect(await screen.findByText("No feedback here")).toBeInTheDocument();
    expect(
      await screen.findByText("No ratings in the last 30 days."),
    ).toBeInTheDocument();
    empty.unmount();
    api.current.reply({ [LIST]: apiFailure(500) });
    const failed = render();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [LIST]: apiFailure(403) });
    fireEvent.click(retry);
    expect(
      await screen.findByText("Only for owners, admins and reviewers"),
    ).toBeInTheDocument();
    failed.unmount();
    api.current.reset();
    render("member");
    expect(
      screen.getByText("Only for owners, admins and reviewers"),
    ).toBeInTheDocument();
    expect(api.current.calls).toHaveLength(0);
  });
});
