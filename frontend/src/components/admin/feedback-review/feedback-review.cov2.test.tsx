import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminFeedbackReviewPage } from "@/components/admin/AdminFeedbackReviewPage";
import { DetailPanel } from "@/components/admin/feedback-review/DetailPanel";
import { apiError } from "@/components/admin/bots/testSupport";
import type { FeedbackReviewItemResponse } from "@/lib/api/feedback-review";

const mocks = vi.hoisted(() => ({
  role: "admin" as string,
  listFeedbackReviewItems: vi.fn(),
  updateFeedbackReviewItem: vi.fn(),
  convertFeedbackToEvalCase: vi.fn(),
  redactFeedbackDiagnostics: vi.fn(),
  listEvaluationSets: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "u-1",
        email: "admin@example.com",
        role: mocks.role,
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-1",
      },
    },
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));

vi.mock("@/lib/api/feedback-review", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/feedback-review")>();
  return {
    ...actual,
    listFeedbackReviewItems: mocks.listFeedbackReviewItems,
    updateFeedbackReviewItem: mocks.updateFeedbackReviewItem,
    convertFeedbackToEvalCase: mocks.convertFeedbackToEvalCase,
    redactFeedbackDiagnostics: mocks.redactFeedbackDiagnostics,
  };
});

vi.mock("@/lib/api/evaluations", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/evaluations")>();
  return { ...actual, listEvaluationSets: mocks.listEvaluationSets };
});

vi.mock("@/components/verified-answers/CreateVerifiedAnswerModal", () => ({
  CreateVerifiedAnswerModal: ({
    mode,
    onClose,
  }: {
    mode: { kind: string; reviewId: string };
    onClose: () => void;
  }) => (
    <div role="dialog" aria-label="knowledge card modal">
      {mode.kind}:{mode.reviewId}
      <button type="button" onClick={onClose}>
        close knowledge card
      </button>
    </div>
  ),
}));

function item(
  over: Partial<FeedbackReviewItemResponse> & { id?: string } = {},
): FeedbackReviewItemResponse {
  const { id = "1", ...rest } = over;
  return {
    review_id: `rev-${id}`,
    feedback_id: `fb-${id}`,
    organization_id: "org-1",
    status: "new",
    severity: "high",
    reviewer_id: null,
    reviewer_notes: null,
    linked_eval_question_id: null,
    linked_document_id: null,
    resolved_at: null,
    created_at: "2026-06-01T10:00:00Z",
    updated_at: "2026-06-01T10:00:00Z",
    feedback: {
      feedback_id: `fb-${id}`,
      answer_id: "msg-1",
      message_id: "msg-1",
      submitter_user_id: "user-1",
      rating: "down",
      reason: "wrong_citation",
      comment: "Citation is wrong.",
      category: "bad_citation",
      question_text: `Question ${id}?`,
      answer_text: `Answer ${id}.`,
      model_name: "gpt-4o",
      llm_provider: "openai",
      citations: [{}, {}],
      retrieval_diagnostics: {},
      trust_metadata: { a: 1, b: 2, c: 3 },
      confidence_score: 0.55,
      redacted_at: null,
      converted_to_eval_question_id: null,
      trace_id: "trace-xyz",
      selected_citation_ids: null,
      submitted_at: "2026-06-01T09:55:00Z",
    },
    message: {
      message_id: "msg-1",
      session_id: "sess-1",
      content_preview: "Preview text",
      confidence_score: 0.55,
      model_name: "gpt-4o",
      latency_ms: 890,
      created_at: "2026-06-01T09:50:00Z",
    },
    ...rest,
  } as FeedbackReviewItemResponse;
}

function page(items: FeedbackReviewItemResponse[], total = items.length) {
  return { items, total, limit: 20, offset: 0 };
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AdminFeedbackReviewPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.role = "admin";
  mocks.listFeedbackReviewItems.mockResolvedValue(page([item()]));
  mocks.listEvaluationSets.mockResolvedValue({
    items: [
      { evaluation_set_id: "set-1", name: "My Dataset", status: "draft" },
    ],
    total: 1,
  });
});

describe("results table", () => {
  it("renders each status, rating and preview fallback", async () => {
    mocks.listFeedbackReviewItems.mockResolvedValue(
      page([
        item({ id: "1", status: "needs_document_update", severity: "medium" }),
        item({
          id: "2",
          status: "needs_prompt_retrieval_fix",
          severity: "low",
        }),
        item({ id: "3", status: "eval_created" }),
        item({ id: "4", status: "needs_document" }),
        item({ id: "5", status: "fixed" }),
        item({ id: "6", status: "rejected" }),
        item({
          id: "7",
          status: "triaged",
          feedback: {
            ...item().feedback!,
            feedback_id: "fb-7",
            rating: "up",
            question_text: null,
            category: null,
          },
        }),
        item({ id: "8", feedback: null }),
        item({
          id: "9",
          feedback: null,
          message: null,
        }),
      ]),
    );
    renderPage();
    const table = within(await screen.findByRole("table"));
    expect(table.getAllByText("Needs document update")).toHaveLength(2);
    expect(table.getByText("Needs prompt/retrieval fix")).toBeInTheDocument();
    expect(table.getAllByText("Converted to evaluation")).toHaveLength(1);
    expect(table.getByText("Resolved")).toBeInTheDocument();
    expect(table.getByText("Rejected")).toBeInTheDocument();
    expect(table.getByText("Triaged")).toBeInTheDocument();
    expect(table.getByText("Thumbs up")).toBeInTheDocument();
    // Falls back to the message preview, then to a dash.
    expect(table.getAllByText("Preview text").length).toBeGreaterThan(0);
    expect(table.getAllByText("—").length).toBeGreaterThan(0);
    // The stat cards count open (new/triaged/accepted) and resolved-like rows.
    const openCard = screen.getByText("Open items (page)").closest("article")!;
    expect(within(openCard).getByText("3")).toBeInTheDocument();
    const resolvedCard = screen
      .getByText("Resolved (page)")
      .closest("article")!;
    expect(within(resolvedCard).getByText("3")).toBeInTheDocument();
  });

  it("pages forward and back and disables the edges", async () => {
    mocks.listFeedbackReviewItems.mockResolvedValue(page([item()], 45));
    const user = userEvent.setup();
    renderPage();
    const prev = await screen.findByRole("button", { name: "Previous" });
    const next = screen.getByRole("button", { name: "Next" });
    expect(prev).toBeDisabled();
    expect(screen.getByText("Showing 1 to 20 of 45 items")).toBeInTheDocument();
    await user.click(next);
    await waitFor(() =>
      expect(mocks.listFeedbackReviewItems).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 20, limit: 20 }),
      ),
    );
    await user.click(await screen.findByRole("button", { name: "Previous" }));
    await waitFor(() =>
      expect(mocks.listFeedbackReviewItems).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 0 }),
      ),
    );
  });

  it("shows an error with retry", async () => {
    mocks.listFeedbackReviewItems.mockRejectedValueOnce(apiError(500));
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: /retry/i }));
    expect(await screen.findByText("Question 1?")).toBeInTheDocument();
    expect(mocks.listFeedbackReviewItems).toHaveBeenCalledTimes(2);
  });

  it("shows the unavailable state when the API answers 403", async () => {
    mocks.listFeedbackReviewItems.mockRejectedValue(apiError(403));
    renderPage();
    expect(
      await screen.findByText("Feedback review queue unavailable"),
    ).toBeInTheDocument();
  });

  it("selects a row, then closes the panel from its backdrop", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByText("Question 1?"));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    await user.click(
      screen.getByRole("button", { name: "Close review detail" }),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("filters and export", () => {
  it("applies every filter, exports with them and clears them again", async () => {
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Question 1?");
    const form = screen.getByRole("button", { name: "Apply" }).closest("form")!;
    const f = within(form);
    fireEvent.change(f.getByDisplayValue("All statuses"), {
      target: { value: "triaged" },
    });
    await user.type(
      f.getByPlaceholderText("e.g. wrong_answer"),
      " bad_citation ",
    );
    await user.type(f.getByPlaceholderText("Current workspace"), "ws-1");
    await user.type(f.getByPlaceholderText("Document UUID"), "doc-1");
    await user.type(f.getByPlaceholderText("gpt-4o"), "gpt-4o");
    await user.type(f.getByPlaceholderText("0.0"), "0.2");
    await user.type(f.getByPlaceholderText("1.0"), "0.9");
    fireEvent.change(f.getByDisplayValue("All severities"), {
      target: { value: "high" },
    });
    fireEvent.change(f.getByDisplayValue("All ratings"), {
      target: { value: "down" },
    });
    fireEvent.change(f.getByDisplayValue("All reasons"), {
      target: { value: "hallucination" },
    });
    await user.click(f.getByRole("button", { name: "Apply" }));
    await waitFor(() =>
      expect(mocks.listFeedbackReviewItems).toHaveBeenLastCalledWith({
        status: "triaged",
        category: "bad_citation",
        workspace_id: "ws-1",
        document_id: "doc-1",
        model_name: "gpt-4o",
        confidence_min: 0.2,
        confidence_max: 0.9,
        severity: "high",
        rating: "down",
        reason: "hallucination",
        limit: 20,
        offset: 0,
      }),
    );

    await user.click(screen.getByRole("button", { name: "Export CSV" }));
    expect(click).toHaveBeenCalledTimes(1);

    await user.click(f.getByRole("button", { name: "Clear" }));
    await waitFor(() =>
      expect(mocks.listFeedbackReviewItems).toHaveBeenLastCalledWith(
        expect.objectContaining({
          status: undefined,
          category: undefined,
          reason: undefined,
        }),
      ),
    );
    expect(f.getByDisplayValue("All statuses")).toBeInTheDocument();
    expect(f.getByPlaceholderText("gpt-4o")).toHaveValue("");
    click.mockRestore();
  });

  it("applies a single filter and leaves the other ones unset", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Question 1?");
    await user.type(screen.getByPlaceholderText("gpt-4o"), "claude");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() =>
      expect(mocks.listFeedbackReviewItems).toHaveBeenLastCalledWith(
        expect.objectContaining({
          model_name: "claude",
          status: undefined,
          severity: undefined,
          rating: undefined,
        }),
      ),
    );
  });

  it("shows the restricted state to non-admin roles without loading", () => {
    mocks.role = "member";
    renderPage();
    expect(
      screen.getByText("Feedback review queue restricted"),
    ).toBeInTheDocument();
    expect(mocks.listFeedbackReviewItems).not.toHaveBeenCalled();
  });
});

describe("detail panel", () => {
  async function open(i = item()) {
    mocks.listFeedbackReviewItems.mockResolvedValue(page([i]));
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Review" }));
    return { user, panel: await screen.findByRole("dialog") };
  }

  it("shows every captured diagnostic of the original feedback", async () => {
    const { panel } = await open(item({ resolved_at: "2026-06-02T10:00:00Z" }));
    const p = within(panel);
    expect(p.getByText("wrong_citation")).toBeInTheDocument();
    expect(p.getByText("Citation is wrong.")).toBeInTheDocument();
    expect(p.getByText("openai")).toBeInTheDocument();
    expect(p.getByText("55.0%")).toBeInTheDocument();
    expect(p.getByText("2 captured")).toBeInTheDocument();
    expect(p.getByText("trace-xyz")).toBeInTheDocument();
    expect(p.getByText("3 fields")).toBeInTheDocument();
    expect(p.getByText("Resolved:")).toBeInTheDocument();
    expect(p.getByText("rev-1")).toBeInTheDocument();
  });

  it("omits optional diagnostics that were not captured", async () => {
    const base = item();
    const { panel } = await open(
      item({
        feedback: {
          ...base.feedback!,
          reason: null,
          comment: null,
          model_name: null,
          llm_provider: null,
          confidence_score: null,
          citations: null,
          trace_id: null,
          trust_metadata: null,
          category: null,
        } as never,
      }),
    );
    const p = within(panel);
    for (const label of [
      "Reason",
      "Comment",
      "Model",
      "Provider",
      "Confidence",
      "Citations",
      "Trace",
      "Trust",
    ]) {
      expect(p.queryByText(label)).toBeNull();
    }
  });

  it("falls back to the original message when no question was captured", async () => {
    const base = item();
    const { panel } = await open(
      item({ feedback: { ...base.feedback!, question_text: null } as never }),
    );
    expect(within(panel).getByText("Original answer")).toBeInTheDocument();
    expect(
      within(panel).getByText("Confidence: 55.0% · gpt-4o · 890 ms"),
    ).toBeInTheDocument();
  });

  it("shows the original message without optional stats", async () => {
    const base = item();
    const { panel } = await open(
      item({
        feedback: { ...base.feedback!, question_text: null } as never,
        message: {
          ...base.message!,
          confidence_score: null,
        } as never,
      }),
    );
    expect(within(panel).getByText("Preview text")).toBeInTheDocument();
    expect(within(panel).queryByText(/ms$/)).toBeNull();
  });

  it("renders without feedback or message sections", async () => {
    const { panel } = await open(item({ feedback: null, message: null }));
    const p = within(panel);
    expect(p.queryByText("Original feedback")).toBeNull();
    expect(p.queryByText("Original answer")).toBeNull();
    expect(p.queryByRole("button", { name: "Redact diagnostics" })).toBeNull();
    expect(
      p.getByRole("button", { name: "Convert to eval case" }),
    ).toBeInTheDocument();
  });

  it("hides the quick actions for an item without a review id", async () => {
    const { panel } = await open(item({ review_id: "" }));
    expect(
      within(panel).queryByRole("button", { name: "Save as knowledge card" }),
    ).toBeNull();
    expect(
      within(panel).queryByRole("button", { name: "Convert to eval case" }),
    ).toBeNull();
  });

  it("omits stats when latency and model are missing", async () => {
    const base = item();
    const { panel } = await open(
      item({
        feedback: { ...base.feedback!, question_text: null } as never,
        message: {
          ...base.message!,
          model_name: null,
          latency_ms: null,
        } as never,
      }),
    );
    expect(within(panel).getByText("Confidence: 55.0%")).toBeInTheDocument();
  });

  it("saves the stored triage fields and refreshes the panel", async () => {
    mocks.updateFeedbackReviewItem.mockResolvedValue(
      item({ status: "resolved", severity: "low" }),
    );
    const { user } = await open();
    await user.click(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: "Save changes",
      }),
    );
    await waitFor(() =>
      expect(mocks.updateFeedbackReviewItem).toHaveBeenCalledWith("rev-1", {
        status: "new",
        severity: "high",
        reviewer_notes: null,
        reviewer_id: null,
        linked_eval_question_id: null,
        linked_document_id: null,
      }),
    );
  });

  it("sends every edited triage field", async () => {
    // Rendered on its own: on the full page a list refresh can re-render the
    // panel while typing, which makes an edit-then-save sequence timing dependent.
    const onUpdate = vi.fn();
    const user = userEvent.setup();
    render(
      <DetailPanel
        item={item()}
        onClose={vi.fn()}
        onUpdate={onUpdate}
        onConvert={vi.fn()}
        onRedact={vi.fn()}
        onSaveAsKnowledgeCard={vi.fn()}
        isUpdating={false}
      />,
    );
    fireEvent.change(screen.getByDisplayValue("New"), {
      target: { value: "accepted" },
    });
    fireEvent.change(screen.getByDisplayValue("High"), {
      target: { value: "medium" },
    });
    await user.type(screen.getByLabelText("Reviewer notes"), "  looks bad ");
    await user.type(screen.getByLabelText("Assignee reviewer ID"), "rev-9");
    await user.type(screen.getByLabelText("Linked eval question ID"), "eq-9");
    await user.type(screen.getByLabelText("Linked document ID"), "doc-9");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(onUpdate).toHaveBeenCalledWith("rev-1", {
      status: "accepted",
      severity: "medium",
      reviewer_notes: "looks bad",
      reviewer_id: "rev-9",
      linked_eval_question_id: "eq-9",
      linked_document_id: "doc-9",
    });
  });

  it("shows a saving label while the update is pending", async () => {
    mocks.updateFeedbackReviewItem.mockImplementation(
      () => new Promise(() => {}),
    );
    const { user, panel } = await open();
    await user.click(
      within(panel).getByRole("button", { name: "Save changes" }),
    );
    expect(
      await within(panel).findByRole("button", { name: "Saving..." }),
    ).toBeDisabled();
  });

  it("shows the API message when saving fails", async () => {
    mocks.updateFeedbackReviewItem.mockRejectedValue(apiError(500));
    const { user, panel } = await open();
    await user.click(
      within(panel).getByRole("button", { name: "Save changes" }),
    );
    await waitFor(() =>
      expect(mocks.updateFeedbackReviewItem).toHaveBeenCalledTimes(1),
    );
    expect(
      await screen.findByText(/something went wrong|server|error/i),
    ).toBeInTheDocument();
  });

  it("redacts diagnostics and updates the open panel", async () => {
    const base = item();
    mocks.redactFeedbackDiagnostics.mockResolvedValue(
      item({
        feedback: {
          ...base.feedback!,
          redacted_at: "2026-06-02T10:00:00Z",
        } as never,
      }),
    );
    const { user, panel } = await open();
    await user.click(
      within(panel).getByRole("button", { name: "Redact diagnostics" }),
    );
    expect(
      await screen.findByText(/Diagnostics redacted on/),
    ).toBeInTheDocument();
    expect(mocks.redactFeedbackDiagnostics).toHaveBeenCalledWith("fb-1");
  });

  it("keeps the panel on another item when a different feedback is redacted", async () => {
    mocks.redactFeedbackDiagnostics.mockResolvedValue(item({ id: "other" }));
    const { user, panel } = await open();
    await user.click(
      within(panel).getByRole("button", { name: "Redact diagnostics" }),
    );
    await waitFor(() =>
      expect(mocks.redactFeedbackDiagnostics).toHaveBeenCalled(),
    );
    expect(screen.queryByText(/Diagnostics redacted on/)).toBeNull();
  });

  it("opens and closes the knowledge card modal for the review", async () => {
    const { user, panel } = await open();
    await user.click(
      within(panel).getByRole("button", { name: "Save as knowledge card" }),
    );
    expect(await screen.findByText("from-feedback:rev-1")).toBeInTheDocument();
    await user.click(
      screen.getByRole("button", { name: "close knowledge card" }),
    );
    expect(screen.queryByText("from-feedback:rev-1")).toBeNull();
  });
});

describe("convert to eval modal", () => {
  async function openModal() {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Review" }));
    await user.click(
      await screen.findByRole("button", { name: "Convert to eval case" }),
    );
    return {
      user,
      modal: await screen.findByRole("dialog", {
        name: "Convert to evaluation case",
      }),
    };
  }

  it("shows a loading message while datasets load", async () => {
    mocks.listEvaluationSets.mockImplementation(() => new Promise(() => {}));
    const { modal } = await openModal();
    expect(within(modal).getByText("Loading datasets…")).toBeInTheDocument();
    expect(
      within(modal).getByRole("button", { name: "Convert" }),
    ).toBeDisabled();
  });

  it("converts with the chosen difficulty and notes, then closes everything", async () => {
    mocks.convertFeedbackToEvalCase.mockResolvedValue({});
    const { user, modal } = await openModal();
    const m = within(modal);
    await user.selectOptions(
      await m.findByLabelText("Evaluation dataset"),
      "set-1",
    );
    await user.selectOptions(m.getByLabelText("Difficulty"), "hard");
    await user.type(m.getByLabelText("Reviewer notes (optional)"), " note ");
    await user.click(m.getByRole("button", { name: "Convert" }));
    await waitFor(() =>
      expect(mocks.convertFeedbackToEvalCase).toHaveBeenCalledWith("rev-1", {
        evaluation_set_id: "set-1",
        default_difficulty: "hard",
        reviewer_notes: "note",
      }),
    );
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: "Convert to evaluation case" }),
      ).toBeNull(),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows a pending label, then the error message when conversion fails", async () => {
    let reject: (e: unknown) => void = () => {};
    mocks.convertFeedbackToEvalCase.mockImplementationOnce(
      () => new Promise((_, r) => (reject = r)),
    );
    const { user, modal } = await openModal();
    const m = within(modal);
    await user.selectOptions(
      await m.findByLabelText("Evaluation dataset"),
      "set-1",
    );
    await user.click(m.getByRole("button", { name: "Convert" }));
    expect(
      await m.findByRole("button", { name: "Converting…" }),
    ).toBeDisabled();
    expect(m.getByRole("button", { name: "Cancel" })).toBeDisabled();
    reject(apiError(500));
    await waitFor(() =>
      expect(m.getByRole("button", { name: "Convert" })).toBeEnabled(),
    );
    expect(modal.querySelector("p.text-rose-700")).not.toBeNull();
  });

  it("closes from Cancel, the X button and the backdrop", async () => {
    const { user, modal } = await openModal();
    await user.click(within(modal).getByRole("button", { name: "Cancel" }));
    expect(
      screen.queryByRole("dialog", { name: "Convert to evaluation case" }),
    ).toBeNull();

    await user.click(
      screen.getByRole("button", { name: "Convert to eval case" }),
    );
    const second = await screen.findByRole("dialog", {
      name: "Convert to evaluation case",
    });
    await user.click(within(second).getByRole("button", { name: "Close" }));
    expect(
      screen.queryByRole("dialog", { name: "Convert to evaluation case" }),
    ).toBeNull();

    await user.click(
      screen.getByRole("button", { name: "Convert to eval case" }),
    );
    const third = await screen.findByRole("dialog", {
      name: "Convert to evaluation case",
    });
    // A click inside the card keeps it open; one on the backdrop closes it.
    await user.click(within(third).getByText("Evaluation dataset"));
    expect(third).toBeInTheDocument();
    await user.click(third);
    expect(
      screen.queryByRole("dialog", { name: "Convert to evaluation case" }),
    ).toBeNull();
  });
});
