import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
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
      <KnowledgeCard answer={a} queryKey={["kc"]} {...props} />
    </QueryClientProvider>,
  );
  return { invalidate };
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
    expect(screen.getByText("Document abcdef12…")).toBeInTheDocument();
    expect(screen.getByText("[2]")).toBeInTheDocument();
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
    await user.type(
      screen.getByLabelText("Rejection reason (required)"),
      "no sources",
    );
    await user.click(confirm);
    await waitFor(() =>
      expect(mocks.api.rejectVerifiedAnswer).toHaveBeenCalledWith(
        "a1",
        "no sources",
      ),
    );
    await waitFor(() =>
      expect(screen.queryByLabelText("Rejection reason (required)")).toBeNull(),
    );
  });

  it("cancels the rejection form", async () => {
    const user = userEvent.setup();
    renderCard(answer({ status: "pending_review" }));
    await user.click(screen.getByRole("button", { name: "Reject" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByLabelText("Rejection reason (required)")).toBeNull();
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
    const confirm = vi.spyOn(window, "confirm");
    const user = userEvent.setup();
    renderCard(answer({ status: "published" }));
    confirm.mockReturnValueOnce(false);
    await user.click(screen.getByRole("button", { name: "Deprecate" }));
    expect(mocks.api.deprecateVerifiedAnswer).not.toHaveBeenCalled();
    confirm.mockReturnValueOnce(true);
    await user.click(screen.getByRole("button", { name: "Deprecate" }));
    await waitFor(() =>
      expect(mocks.api.deprecateVerifiedAnswer).toHaveBeenCalledWith("a1"),
    );
  });

  it("restores a deprecated card only after confirmation and explains the state", async () => {
    const confirm = vi.spyOn(window, "confirm");
    const user = userEvent.setup();
    renderCard(answer({ status: "deprecated", is_stale: true }));
    expect(screen.getByText(/has been deprecated/)).toBeInTheDocument();
    expect(screen.queryByText(/past its review or expiry date/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Archive" })).toBeNull();
    confirm.mockReturnValueOnce(false);
    await user.click(screen.getByRole("button", { name: "Restore" }));
    expect(mocks.api.restoreVerifiedAnswer).not.toHaveBeenCalled();
    confirm.mockReturnValueOnce(true);
    await user.click(screen.getByRole("button", { name: "Restore" }));
    await waitFor(() =>
      expect(mocks.api.restoreVerifiedAnswer).toHaveBeenCalledWith("a1"),
    );
  });

  it("archives only after confirmation", async () => {
    const confirm = vi.spyOn(window, "confirm");
    const user = userEvent.setup();
    renderCard(answer({ status: "published", is_stale: true }));
    expect(
      screen.getByText(/past its review or expiry date/),
    ).toBeInTheDocument();
    confirm.mockReturnValueOnce(false);
    await user.click(screen.getByRole("button", { name: "Archive" }));
    expect(mocks.api.archiveVerifiedAnswer).not.toHaveBeenCalled();
    confirm.mockReturnValueOnce(true);
    await user.click(screen.getByRole("button", { name: "Archive" }));
    await waitFor(() =>
      expect(mocks.api.archiveVerifiedAnswer).toHaveBeenCalledWith("a1"),
    );
  });

  it("duplicates and reports the new answer id", async () => {
    mocks.api.duplicateVerifiedAnswer.mockResolvedValue({ answer_id: "a2" });
    const onDuplicated = vi.fn();
    const user = userEvent.setup();
    renderCard(answer(), { onDuplicated });
    await user.click(screen.getByRole("button", { name: "Duplicate" }));
    await waitFor(() => expect(onDuplicated).toHaveBeenCalledWith("a2"));
  });

  it("duplicates without an onDuplicated callback", async () => {
    mocks.api.duplicateVerifiedAnswer.mockResolvedValue({ answer_id: "a2" });
    const user = userEvent.setup();
    renderCard(answer());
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
  it("lets reviewers approve but not publish, archive or restore", () => {
    mocks.role = "reviewer";
    renderCard(answer({ status: "pending_review" }));
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Duplicate" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Archive" })).toBeNull();
  });

  it("lets members submit and duplicate drafts only", () => {
    mocks.role = "member";
    renderCard(answer());
    expect(
      screen.getByRole("button", { name: "Submit for review" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Duplicate" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Archive" })).toBeNull();
  });

  it("shows no actions to viewers", () => {
    mocks.role = "viewer";
    renderCard(answer({ status: "pending_review" }));
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Duplicate" })).toBeNull();
  });

  it("hides actions and the details link when showActions is false and renders tags", () => {
    renderCard(answer({ tags: " billing , ,refund " }), { showActions: false });
    expect(screen.queryByRole("link", { name: "View details" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Duplicate" })).toBeNull();
    expect(screen.getByText("billing")).toBeInTheDocument();
    expect(screen.getByText("refund")).toBeInTheDocument();
  });

  it("links to the admin detail page by default", () => {
    renderCard(answer());
    expect(screen.getByRole("link", { name: "View details" })).toHaveAttribute(
      "href",
      "/admin/verified-answers/a1",
    );
  });
});
