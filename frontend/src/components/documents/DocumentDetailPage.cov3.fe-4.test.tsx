import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DocumentDetailPage } from "@/components/documents/DocumentDetailPage";

const hook = vi.hoisted(() => ({ ctl: {} as Record<string, unknown> }));

vi.mock("@/components/documents/detail/useDocumentDetail", () => ({
  useDocumentDetail: () => hook.ctl,
}));
vi.mock("@/components/documents/detail/CitationEvidenceCallout", () => ({
  CitationEvidenceCallout: () => null,
}));
vi.mock("@/components/documents/detail/DocumentDetailTabs", () => ({
  DocumentDetailTabs: () => null,
}));
vi.mock("@/components/documents/detail/DocumentDetailActions", () => ({
  DocumentDetailActions: () => null,
}));
vi.mock("@/components/chat/DocumentPreviewModal", () => ({
  CitationPreviewDrawer: ({
    initialIndex,
    onClose,
  }: {
    initialIndex: number;
    onClose: () => void;
  }) => (
    <button type="button" onClick={onClose}>
      {`close-preview-${initialIndex}`}
    </button>
  ),
}));

function makeCtl(overrides: Record<string, unknown> = {}) {
  return {
    // Only the states that need words have a help text.
    td: Object.assign((key: string) => key, {
      has: (key: string) => key === "statusHelp.infected",
    }),
    detailQuery: {
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    },
    statusQuery: { refetch: vi.fn() },
    notFoundOrInaccessible: false,
    actionFeedback: null,
    actionRequestId: null,
    detail: undefined,
    graphStatus: null,
    safeBackHref: "/documents",
    currentStatus: null,
    lifecycle: [],
    previewCitationSet: null,
    setPreviewCitationSet: vi.fn(),
    ...overrides,
  };
}

const detail = {
  document_id: "doc-1",
  filename: "report.pdf",
  file_type: "pdf",
  page_count: null,
  chunk_count: 4,
  updated_at: "2026-11-01T00:00:00Z",
};
const loaded = { detail, currentStatus: "indexed" };

describe("DocumentDetailPage shell", () => {
  it("retries both the detail and status queries after a load error", () => {
    const ctl = makeCtl({
      detailQuery: {
        isLoading: false,
        isError: true,
        error: new Error("Detail unavailable"),
        refetch: vi.fn(),
      },
    });
    hook.ctl = ctl;
    render(<DocumentDetailPage documentId="doc-1" />);

    expect(screen.getByText("Detail unavailable")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(ctl.detailQuery.refetch).toHaveBeenCalledTimes(1);
    expect(ctl.statusQuery.refetch).toHaveBeenCalledTimes(1);
  });

  it("appends the trace id to action feedback when there is one", () => {
    hook.ctl = makeCtl({
      ...loaded,
      actionFeedback: "Re-index queued",
      actionRequestId: "req-42",
    });
    render(<DocumentDetailPage documentId="doc-1" />);

    expect(screen.getByRole("status")).toHaveTextContent(
      "Re-index queued (traceId: req-42)",
    );
  });

  it("shows action feedback without a trace suffix", () => {
    hook.ctl = makeCtl({ ...loaded, actionFeedback: "Copied" });
    render(<DocumentDetailPage documentId="doc-1" />);

    expect(screen.getByRole("status").textContent).toBe("Copied");
  });

  it("clears the citation preview when the drawer closes", () => {
    const ctl = makeCtl({
      ...loaded,
      previewCitationSet: { citations: [], initialIndex: 2 },
    });
    hook.ctl = ctl;
    render(<DocumentDetailPage documentId="doc-1" />);

    fireEvent.click(screen.getByRole("button", { name: "close-preview-2" }));

    expect(ctl.setPreviewCitationSet).toHaveBeenCalledWith(null);
  });

  it("shows the loading state and nothing while there is nothing to load", () => {
    hook.ctl = makeCtl({
      detailQuery: { isLoading: true, isError: false, error: null },
    });
    const { rerender } = render(<DocumentDetailPage documentId="doc-1" />);
    expect(screen.getByText("loading")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "back" })).toHaveAttribute(
      "href",
      "/documents",
    );

    hook.ctl = makeCtl();
    rerender(<DocumentDetailPage documentId="doc-1" />);
    expect(screen.queryByText("loading")).not.toBeInTheDocument();
  });

  it("warns about a document that is not fresh and a failed graph run", () => {
    hook.ctl = makeCtl({
      ...loaded,
      detail: { ...detail, page_count: 9, review_status: "stale" },
      graphStatus: "failed",
    });
    render(<DocumentDetailPage documentId="doc-1" />);

    expect(screen.getByText("freshnessWarning")).toBeInTheDocument();
    expect(screen.getByText("graphStatuses.failed")).toBeInTheDocument();
    expect(screen.getByText("9")).toBeInTheDocument();
  });

  it("explains a state that needs words, such as an infected file", () => {
    hook.ctl = makeCtl({ ...loaded, currentStatus: "infected" });
    render(<DocumentDetailPage documentId="doc-1" />);

    expect(screen.getByText("statuses.infected")).toBeInTheDocument();
    expect(screen.getByText("statusHelp.infected")).toBeInTheDocument();
  });

  it("keeps quiet about a finished graph run and a current document", () => {
    hook.ctl = makeCtl({
      ...loaded,
      detail: { ...detail, review_status: "current" },
      graphStatus: "completed",
    });
    render(<DocumentDetailPage documentId="doc-1" />);

    expect(screen.queryByText("freshnessWarning")).not.toBeInTheDocument();
    expect(screen.queryByText(/graphStatuses/)).not.toBeInTheDocument();
    expect(screen.getByText("-")).toBeInTheDocument();
  });
});
