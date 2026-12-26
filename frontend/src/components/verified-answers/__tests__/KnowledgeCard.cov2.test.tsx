import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { KnowledgeCard } from "@/components/verified-answers/KnowledgeCard";
import type {
  CitationResponse,
  VerifiedAnswerResponse,
} from "@/lib/api/verified-answers";

const mocks = vi.hoisted(() => ({
  role: "admin" as string | null,
  api: {
    submitForReview: vi.fn(),
    approveVerifiedAnswer: vi.fn(),
    rejectVerifiedAnswer: vi.fn(),
    publishVerifiedAnswer: vi.fn(),
    archiveVerifiedAnswer: vi.fn(),
    deprecateVerifiedAnswer: vi.fn(),
    restoreVerifiedAnswer: vi.fn(),
    duplicateVerifiedAnswer: vi.fn(),
  },
}));

vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ role: mocks.role }),
}));

vi.mock("@/lib/api/verified-answers", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/verified-answers")>();
  return { ...actual, ...mocks.api };
});

vi.mock("@/components/chat/DocumentPreviewModal", () => ({
  CitationPreviewDrawer: ({
    citations,
    initialIndex,
    onClose,
  }: {
    citations: { citation_id: string }[];
    initialIndex: number;
    onClose: () => void;
  }) => (
    <div role="dialog" aria-label="citation preview">
      {citations.map((c) => c.citation_id).join(",")}@{initialIndex}
      <button type="button" onClick={onClose}>
        close preview
      </button>
    </div>
  ),
}));

function cit(over: Partial<CitationResponse>): CitationResponse {
  return {
    citation_id: "c1",
    answer_id: "a1",
    document_id: "doc-1234567890",
    chunk_id: null,
    page_number: null,
    text_snippet: "snippet",
    citation_order: 0,
    ...over,
  } as CitationResponse;
}

function answer(over: Partial<VerifiedAnswerResponse> = {}) {
  return {
    answer_id: "a1",
    organization_id: "org-1",
    title: "Refund Policy",
    question: "How do I get a refund?",
    answer_text: "Line one\nLine two",
    status: "draft",
    tags: null,
    collection_id: null,
    owner_id: null,
    requires_citations: false,
    review_date: null,
    expiry_date: null,
    approved_by_id: null,
    approved_at: null,
    published_at: null,
    deprecated_at: null,
    restored_at: null,
    rejection_note: null,
    source_message_id: null,
    created_by_id: null,
    is_stale: false,
    citations: [],
    created_at: "2026-06-24T00:00:00Z",
    updated_at: "2026-06-24T00:00:00Z",
    ...over,
  } as VerifiedAnswerResponse;
}

function renderCard(
  a: VerifiedAnswerResponse,
  props: Partial<React.ComponentProps<typeof KnowledgeCard>> = {},
) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const invalidate = vi.spyOn(qc, "invalidateQueries");
  render(
    <QueryClientProvider client={qc}>
      <KnowledgeCard defaultOpen answer={a} queryKey={["kc"]} {...props} />
    </QueryClientProvider>,
  );
  return { invalidate };
}

/** Opens the "More actions" menu of the card. */
async function openMenu() {
  await userEvent.click(screen.getByRole("button", { name: /^More actions/ }));
}

/** Picks an action from the menu and answers its question. */
async function pick(action: string, answerWith: string) {
  await openMenu();
  await userEvent.click(screen.getByRole("button", { name: action }));
  await userEvent.click(
    within(screen.getByRole("dialog", { name: action })).getByRole("button", {
      name: answerWith,
    }),
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.role = "admin";
  for (const fn of Object.values(mocks.api)) fn.mockResolvedValue({});
});
afterEach(() => vi.restoreAllMocks());

describe("citations", () => {
  it("truncates long snippets, falls back to the document id and shows pages", () => {
    renderCard(
      answer({
        citations: [
          cit({
            citation_id: "c1",
            text_snippet: "x".repeat(130),
            page_number: 4,
          }),
          cit({
            citation_id: "c2",
            document_id: "abcdef12-rest",
            text_snippet: null,
            citation_order: 1,
          }),
        ],
      }),
    );
    expect(screen.getByText(/x{120}…/)).toBeInTheDocument();
    expect(screen.getByText("p. 4")).toBeInTheDocument();
    expect(screen.getByText("Document abcdef12")).toBeInTheDocument();
    expect(screen.getByText("2.")).toBeInTheDocument();
  });

  it("previews the sibling citations of the same document at the clicked index", async () => {
    const user = userEvent.setup();
    renderCard(
      answer({
        citations: [
          cit({ citation_id: "c1", document_id: "d1", text_snippet: "first" }),
          cit({
            citation_id: "c2",
            document_id: "d2",
            text_snippet: "other",
            citation_order: 1,
          }),
          cit({
            citation_id: "c3",
            document_id: "d1",
            text_snippet: "third",
            citation_order: 2,
          }),
        ],
      }),
    );
    await user.click(screen.getByRole("button", { name: /third/ }));
    expect(
      screen.getByRole("dialog", { name: "citation preview" }),
    ).toHaveTextContent("c1,c3@1");
    await user.click(screen.getByRole("button", { name: "close preview" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("workflow actions", () => {
  it("submits a draft for review and invalidates the list", async () => {
    const user = userEvent.setup();
    const { invalidate } = renderCard(answer());
    await user.click(screen.getByRole("button", { name: "Submit for review" }));
    await waitFor(() =>
      expect(mocks.api.submitForReview).toHaveBeenCalledWith("a1"),
    );
    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({ queryKey: ["kc"] }),
    );
  });

  it("approves a pending card", async () => {
    const user = userEvent.setup();
    renderCard(answer({ status: "pending_review" }));
    await user.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() =>
      expect(mocks.api.approveVerifiedAnswer).toHaveBeenCalledWith("a1"),
    );
  });

  it("rejects with a note, then hides the form", async () => {
    const user = userEvent.setup();
    renderCard(answer({ status: "pending_review" }));
    await user.click(screen.getByRole("button", { name: "Reject" }));
    const confirm = screen.getByRole("button", { name: "Confirm rejection" });
    expect(confirm).toBeDisabled();
    await user.type(screen.getByLabelText(/^Reason/), "no sources");
    await user.click(confirm);
    await waitFor(() =>
      expect(mocks.api.rejectVerifiedAnswer).toHaveBeenCalledWith(
        "a1",
        "no sources",
      ),
    );
    await waitFor(() => expect(screen.queryByLabelText(/^Reason/)).toBeNull());
  });

  it("cancels the rejection form", async () => {
    const user = userEvent.setup();
    renderCard(answer({ status: "pending_review" }));
    await user.click(screen.getByRole("button", { name: "Reject" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByLabelText(/^Reason/)).toBeNull();
    expect(mocks.api.rejectVerifiedAnswer).not.toHaveBeenCalled();
  });

  it("publishes an approved card", async () => {
    const user = userEvent.setup();
    renderCard(answer({ status: "approved" }));
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() =>
      expect(mocks.api.publishVerifiedAnswer).toHaveBeenCalledWith("a1"),
    );
  });

  it("deprecates a published card only after confirmation", async () => {
    renderCard(answer({ status: "published" }));
    await pick("Deprecate", "Cancel");
    expect(mocks.api.deprecateVerifiedAnswer).not.toHaveBeenCalled();
    await pick("Deprecate", "Deprecate");
    await waitFor(() =>
      expect(mocks.api.deprecateVerifiedAnswer).toHaveBeenCalledWith("a1"),
    );
  });

  it("restores a deprecated card only after confirmation and explains the state", async () => {
    renderCard(answer({ status: "deprecated", is_stale: true }));
    expect(screen.getByText(/This answer is deprecated/)).toBeInTheDocument();
    expect(screen.queryByText(/past its review or expiry date/)).toBeNull();
    await openMenu();
    expect(screen.queryByRole("button", { name: "Archive" })).toBeNull();
    await userEvent.keyboard("{Escape}");
    await pick("Restore", "Cancel");
    expect(mocks.api.restoreVerifiedAnswer).not.toHaveBeenCalled();
    await pick("Restore", "Restore");
    await waitFor(() =>
      expect(mocks.api.restoreVerifiedAnswer).toHaveBeenCalledWith("a1"),
    );
  });

  it("archives only after confirmation", async () => {
    renderCard(answer({ status: "published", is_stale: true }));
    expect(
      screen.getByText(/past its review or expiry date/),
    ).toBeInTheDocument();
    await pick("Archive", "Cancel");
    expect(mocks.api.archiveVerifiedAnswer).not.toHaveBeenCalled();
    await pick("Archive", "Archive");
    await waitFor(() =>
      expect(mocks.api.archiveVerifiedAnswer).toHaveBeenCalledWith("a1"),
    );
  });

  it("duplicates and reports the new answer id", async () => {
    mocks.api.duplicateVerifiedAnswer.mockResolvedValue({ answer_id: "a2" });
    const onDuplicated = vi.fn();
    const user = userEvent.setup();
    renderCard(answer(), { onDuplicated });
    await openMenu();
    await user.click(screen.getByRole("button", { name: "Duplicate" }));
    await waitFor(() => expect(onDuplicated).toHaveBeenCalledWith("a2"));
  });

  it("duplicates without an onDuplicated callback", async () => {
    mocks.api.duplicateVerifiedAnswer.mockResolvedValue({ answer_id: "a2" });
    const user = userEvent.setup();
    renderCard(answer());
    await openMenu();
    await user.click(screen.getByRole("button", { name: "Duplicate" }));
    await waitFor(() =>
      expect(mocks.api.duplicateVerifiedAnswer).toHaveBeenCalledWith("a1"),
    );
  });

  it("shows a failed action's message as an alert", async () => {
    mocks.api.submitForReview.mockRejectedValue(new Error("Boom happened"));
    const user = userEvent.setup();
    renderCard(answer());
    await user.click(screen.getByRole("button", { name: "Submit for review" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /Boom happened|wrong/i,
    );
  });
});

describe("roles and display options", () => {
  it("lets reviewers approve but not publish, archive or restore", async () => {
    mocks.role = "reviewer";
    renderCard(answer({ status: "pending_review" }));
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
    await openMenu();
    expect(
      screen.getByRole("button", { name: "Duplicate" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Archive" })).toBeNull();
  });

  it("lets members submit and duplicate drafts only", async () => {
    mocks.role = "member";
    renderCard(answer());
    expect(
      screen.getByRole("button", { name: "Submit for review" }),
    ).toBeInTheDocument();
    await openMenu();
    expect(
      screen.getByRole("button", { name: "Duplicate" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Archive" })).toBeNull();
  });

  it("shows no actions to viewers", () => {
    mocks.role = "viewer";
    renderCard(answer({ status: "pending_review" }));
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.queryByRole("button", { name: /More actions/ })).toBeNull();
  });

  it("hides the actions when showActions is false and renders tags", () => {
    renderCard(answer({ tags: " billing , ,refund " }), { showActions: false });
    expect(screen.queryByRole("button", { name: /More actions/ })).toBeNull();
    expect(screen.getByText("billing")).toBeInTheDocument();
    expect(screen.getByText("refund")).toBeInTheDocument();
  });

  it("shows the title and question, and opens the answer on demand", async () => {
    renderCard(
      answer({
        status: "published",
        review_date: "2026-08-01",
        expiry_date: "2027-01-01",
      }),
      { defaultOpen: false },
    );
    const row = screen.getByRole("button", { name: /Refund Policy/ });
    expect(row).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Line one")).toBeNull();
    // Verified is the normal state and needs no label.
    expect(screen.queryByText("Verified")).toBeNull();

    await userEvent.click(row);
    expect(screen.getByText("Line one")).toBeInTheDocument();
    expect(screen.getByText("Expires 2027-01-01")).toBeInTheDocument();
    expect(screen.getByText("Review due 2026-08-01")).toBeInTheDocument();
    await userEvent.click(row);
    expect(screen.queryByText("Line one")).toBeNull();
  });
});
