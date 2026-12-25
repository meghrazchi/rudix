import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ copy: vi.fn(async () => undefined) }));

vi.mock("@/lib/export-utils", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/export-utils")>()),
  copyToClipboard: h.copy,
}));

import { CitationDetails } from "@/components/chat/CitationDetails";
import type { ChatCitationResponse } from "@/lib/api/chat";

function cit(over: Record<string, unknown> = {}): ChatCitationResponse {
  return {
    document_id: "d1",
    chunk_id: "chunk-12345678-abc",
    filename: "policy.pdf",
    text_snippet: "Relevant snippet text for the citation.",
    ...over,
  } as unknown as ChatCitationResponse;
}

function panel(over: Record<string, unknown> = {}) {
  return {
    previewCitationSet: null,
    setPreviewCitationSet: vi.fn(),
    previewCitationIndex: 0,
    activePreviewCitationChunkQuery: { isLoading: false },
    activePreviewCitationChunk: null,
    activePreviewCitationTitle: "Policy",
    activePreviewCitationDocumentHref: "/documents/d1",
    activePreviewCitationScore: 0.82,
    activePreviewCitationScorePercent: 82,
    relatedPreviewCitations: [],
    ...over,
  };
}

function renderDetails(
  citation: ChatCitationResponse,
  panelOver: Record<string, unknown> = {},
) {
  const p = panel(panelOver);
  render(
    <CitationDetails panel={p as never} activePreviewCitation={citation} />,
  );
  return p;
}

beforeEach(() => h.copy.mockClear());

describe("CitationDetails header and metrics", () => {
  it("shows the page position, provider label and freshness badge", () => {
    renderDetails(
      cit({
        page_number: 3,
        source_provider_label: "Confluence",
        doc_expired_warning: true,
        source_section: "Leave > Annual",
        source_last_synced_at: "2026-05-01T00:00:00Z",
      }),
    );
    expect(screen.getByText("Confluence")).toBeInTheDocument();
    expect(screen.getByText("Expired")).toBeInTheDocument();
    expect(screen.getByText(/Leave > Annual/)).toBeInTheDocument();
    expect(screen.getByText("Page 3")).toBeInTheDocument();
    expect(screen.getByText(/synced/i)).toBeInTheDocument();
  });

  it("shows a review state and other states as named by the server", () => {
    const { unmount } = render(
      <CitationDetails
        panel={panel() as never}
        activePreviewCitation={cit({ doc_review_status: "stale" })}
      />,
    );
    expect(screen.getByText("Stale")).toHaveClass("text-app-warning");
    unmount();
    renderDetails(cit({ source_trust_status: "high_trust" }));
    expect(screen.getByText("high trust")).toBeInTheDocument();
  });

  it("shows a short chunk id when there is no page number", () => {
    renderDetails(cit({ page_number: null }));
    expect(screen.getByText(/chunk-12/)).toBeInTheDocument();
  });

  it("leaves the position out when neither page nor chunk are known", () => {
    renderDetails(cit({ page_number: null, chunk_id: "" }));
    expect(screen.queryByText("Position")).toBeNull();
  });

  it("handles a citation without title, href or score", () => {
    renderDetails(cit({ filename: null }), {
      activePreviewCitationTitle: null,
      activePreviewCitationDocumentHref: null,
      activePreviewCitationScorePercent: null,
      activePreviewCitationScore: null,
    });
    const links = screen.getAllByRole("link");
    for (const link of links) expect(link).toHaveAttribute("href", "#");
    expect(screen.queryByText(/Relevance/)).toBeNull();
  });
});

describe("CitationDetails excerpt and actions", () => {
  it("shows a loading note while the chunk text loads", () => {
    renderDetails(cit(), {
      activePreviewCitationChunkQuery: { isLoading: true },
    });
    expect(screen.getByText(/loading/i)).toBeInTheDocument();
  });

  it("prefers the chunk text excerpt over the cited snippet", () => {
    const { container } = render(<div />);
    container.remove();
    renderDetails(cit(), {
      activePreviewCitationChunk: {
        chunk_id: "c",
        text: "Full chunk body with Relevant snippet text for the citation. end",
      },
    });
    expect(document.querySelector("mark")?.textContent).toBe(
      "Relevant snippet text for the citation.",
    );
  });

  it("copies share text with the unknown-document fallback title", async () => {
    renderDetails(cit(), { activePreviewCitationTitle: null });
    await userEvent.click(screen.getByRole("button", { name: /share/i }));
    expect(String((h.copy.mock.calls[0] as unknown[])[0])).toContain(
      "Unknown document",
    );
  });

  it("copies a shareable citation text", async () => {
    renderDetails(cit({ page_number: 2 }));
    await userEvent.click(screen.getByRole("button", { name: /share/i }));
    expect(h.copy).toHaveBeenCalledTimes(1);
    expect(String((h.copy.mock.calls[0] as unknown[])[0])).toContain("Policy");
  });
});

describe("CitationDetails related findings", () => {
  it("shows the empty hint when there are no other findings", () => {
    renderDetails(cit());
    expect(screen.getByText(/no other/i)).toBeInTheDocument();
  });

  it("lists related citations and switches to the chosen one", async () => {
    const active = cit();
    const other = cit({
      chunk_id: "chunk-other",
      page_number: 7,
      text_snippet: "Another cited passage that is long enough to show.",
    });
    const noSnippet = cit({ chunk_id: "chunk-none", text_snippet: null });
    const related = [
      { citation: other, index: 1 },
      { citation: noSnippet, index: 2 },
    ];
    const p = renderDetails(active, {
      previewCitationSet: {
        citations: [active, other, noSnippet],
        initialIndex: 0,
      },
      relatedPreviewCitations: related,
    });
    expect(screen.getByText(/Page 7/i)).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: /Another cited/ }),
    );
    expect(p.setPreviewCitationSet).toHaveBeenCalledWith({
      citations: [active, other, noSnippet],
      initialIndex: 1,
    });
  });

  it("falls back to the active citation when no preview set exists", async () => {
    const active = cit();
    const other = cit({ chunk_id: "chunk-other" });
    const p = renderDetails(active, {
      previewCitationSet: null,
      relatedPreviewCitations: [{ citation: other, index: 1 }],
    });
    await userEvent.click(screen.getByRole("button", { name: /CIT-02/ }));
    expect(p.setPreviewCitationSet).toHaveBeenCalledWith({
      citations: [active],
      initialIndex: 1,
    });
  });
});

describe("CitationDetails source facts", () => {
  it("shows the section or the sync date alone", () => {
    renderDetails(cit({ source_section: "Leave > Annual" }));
    expect(screen.getByText(/Leave > Annual/)).toBeInTheDocument();
    expect(screen.queryByText(/synced/i)).toBeNull();
    renderDetails(cit({ source_last_synced_at: "2026-05-01T00:00:00Z" }));
    expect(screen.getByText(/synced/i)).toBeInTheDocument();
  });
});
