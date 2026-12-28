import {
  afterAll,
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";

import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { ChatCitationResponse } from "@/lib/api/chat";
import { DocumentPreviewModal } from "@/components/chat/DocumentPreviewModal";
import { trackFeatureEvent } from "@/lib/analytics";
import { addFrontendBreadcrumb } from "@/lib/observability";
import { renderWithProviders } from "@/test/render";
import { mockDocumentDetail } from "@/test/msw/fixtures";

vi.mock("@/lib/analytics", () => ({
  trackFeatureEvent: vi.fn().mockResolvedValue(undefined),
}));

vi.mock("@/lib/observability", () => ({
  addFrontendBreadcrumb: vi.fn(),
  captureFrontendException: vi.fn(),
}));

const apiBaseUrl = "http://api.test";

const server = setupServer(
  http.get(`${apiBaseUrl}/documents/:id`, () =>
    HttpResponse.json(mockDocumentDetail),
  ),
  // The passage itself is tested with CitedPassageView; here it cannot be opened, so the
  // quote stored with the citation is shown.
  http.get(`${apiBaseUrl}/documents/:id/chunks/:chunk/passage`, () =>
    HttpResponse.json({ detail: "Passage not found" }, { status: 404 }),
  ),
);

const baseCitation: ChatCitationResponse = {
  document_id: "doc-1",
  chunk_id: "chunk-1",
  filename: "Employee-Handbook.pdf",
  page_number: 3,
  score: 0.84,
  similarity_score: 0.81,
  rerank_score: 0.74,
  rerank_rank: 1,
  text_snippet: "Rudix processes enterprise documents securely.",
};

const staleCitation: ChatCitationResponse = {
  ...baseCitation,
  source_trust_status: "stale",
  doc_stale_warning: true,
};

const noChunkCitation = {
  ...baseCitation,
  chunk_id: null,
  text_snippet: "A citation without a chunk id should still render safely.",
} as unknown as ChatCitationResponse;

const mockedTrackFeatureEvent = vi.mocked(trackFeatureEvent);
const mockedAddFrontendBreadcrumb = vi.mocked(addFrontendBreadcrumb);

function render(
  citations: ChatCitationResponse[],
  initialIndex = 0,
  onClose = vi.fn(),
) {
  return renderWithProviders(
    <DocumentPreviewModal
      citations={citations}
      initialIndex={initialIndex}
      onClose={onClose}
    />,
  );
}

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

beforeEach(() => {
  process.env.NEXT_PUBLIC_API_URL = apiBaseUrl;
  Element.prototype.scrollIntoView = vi.fn();
  mockedTrackFeatureEvent.mockClear();
  mockedAddFrontendBreadcrumb.mockClear();
});

describe("DocumentPreviewModal", () => {
  it("renders the cited passage banner with snippet text", async () => {
    render([baseCitation]);

    expect(
      await screen.findByText("Rudix processes enterprise documents securely."),
    ).toBeInTheDocument();
    expect(
      await screen.findByText(/this is the quote as it was cited/i),
    ).toBeInTheDocument();
    // Nothing is marked when the place in the source is not known.
    expect(document.querySelector("mark")).toBeNull();
  });

  it("truncates oversized snippets before rendering", async () => {
    const longSnippet = Array.from({ length: 90 }, () => "Evidence").join(" ");

    render([
      {
        ...baseCitation,
        text_snippet: longSnippet,
      },
    ]);

    expect(
      await screen.findByRole("dialog", { name: /^source: /i }),
    ).toBeInTheDocument();
    expect(screen.queryByText(longSnippet)).not.toBeInTheDocument();
    await waitFor(() =>
      expect(
        screen.getByText((content, element) => {
          return element?.tagName === "BLOCKQUOTE" && content.endsWith("…");
        }),
      ).toBeInTheDocument(),
    );
  });

  it("shows document filename and page number in header", async () => {
    render([baseCitation]);

    expect(
      await screen.findByRole("dialog", { name: /^source: /i }),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /close the source/i }),
      ).toHaveFocus();
    });
    expect((await screen.findAllByText("Page 3")).length).toBeGreaterThan(0);
    expect(await screen.findByText("Avery Owner")).toBeInTheDocument();
    expect(screen.getByText("v3")).toBeInTheDocument();
    expect(screen.getByText("Last synced")).toBeInTheDocument();
  });

  it("names the file type, and nothing about how the file is processed", async () => {
    render([baseCitation]);

    expect(await screen.findByText("PDF")).toBeInTheDocument();
    expect(screen.queryByText("indexed")).toBeNull();
    expect(screen.queryByText(/chunk|score|rerank/i)).toBeNull();
  });

  it("shows connector provenance labels and section context", async () => {
    const citation: ChatCitationResponse = {
      ...baseCitation,
      source_provider_label: "Google Drive",
      source_section: "Policy / Approvals",
      source_deep_link: "https://drive.example.com/doc-1",
    } as unknown as ChatCitationResponse;

    render([citation]);

    expect(await screen.findByText("Confluence")).toBeInTheDocument();
    expect(
      await screen.findByText("Section: Policy / Approvals"),
    ).toBeInTheDocument();
    expect(
      screen.getAllByRole("link", { name: /open original/i })[0],
    ).toHaveAttribute(
      "href",
      "https://confluence.example.test/wiki/spaces/ENG/pages/123",
    );
  });

  it("shows a freshness warning for stale citations", async () => {
    render([staleCitation]);

    expect(
      await screen.findByText(
        "This file has not been checked for a while. It may be out of date.",
      ),
    ).toBeInTheDocument();
  });

  it("shows a freshness warning for unreviewed citations", async () => {
    const citation: ChatCitationResponse = {
      ...baseCitation,
      freshness_state: "unreviewed",
      doc_unreviewed_warning: true,
    };

    render([citation]);

    expect(
      await screen.findByText("Nobody has checked this file yet."),
    ).toBeInTheDocument();
  });

  it("hides connector deep links when the source link is not allowed", async () => {
    server.use(
      http.get(`${apiBaseUrl}/documents/:id`, () =>
        HttpResponse.json(
          {
            ...mockDocumentDetail,
            source_link_allowed: false,
            source_url: null,
          },
          { status: 200 },
        ),
      ),
    );

    render([baseCitation]);

    expect(
      await screen.findByText("You do not have access to the original."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: /open original/i }),
    ).not.toBeInTheDocument();
  });

  it("shows OCR and table extraction warnings when present", async () => {
    const citation: ChatCitationResponse = {
      ...baseCitation,
      doc_ocr_low_confidence_warning: true,
      table_low_confidence_warning: true,
      table_extraction_confidence: 0.31,
      is_table_chunk: true,
      table_caption: "Approval matrix",
      table_row_count: 8,
      table_col_count: 4,
    } as unknown as ChatCitationResponse;

    render([citation]);

    expect(
      await screen.findByText(/scan that is hard to read/i),
    ).toBeInTheDocument();
    expect(
      await screen.findByText(/table could not be read reliably/i),
    ).toBeInTheDocument();
    expect(await screen.findByText("From a table")).toBeInTheDocument();
  });

  it("degrades safely when no chunk id is available", async () => {
    render([noChunkCitation]);

    expect(
      await screen.findByText(
        "A citation without a chunk id should still render safely.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: /view in documents/i }),
    ).toBeNull();
  });

  it("renders chunk text body after successful load", async () => {
    render([baseCitation]);

    expect(
      await screen.findByText("Rudix processes enterprise documents securely."),
    ).toBeInTheDocument();
  });

  it("shows access restricted state on 403 and still shows snippet", async () => {
    server.use(
      http.get(`${apiBaseUrl}/documents/:id`, () =>
        HttpResponse.json({ detail: "Forbidden" }, { status: 403 }),
      ),
    );

    render([baseCitation]);

    expect(
      await screen.findByText("You do not have access to this file"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Rudix processes enterprise documents securely."),
    ).toBeInTheDocument();
  });

  it("shows citation not indexed fallback on 409 and still shows snippet", async () => {
    server.use(
      http.get(`${apiBaseUrl}/documents/:id`, () =>
        HttpResponse.json(
          { detail: { code: "citation_not_indexed" } },
          { status: 409 },
        ),
      ),
    );

    render([baseCitation]);

    expect(
      await screen.findByText("This file is still being read"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Rudix processes enterprise documents securely."),
    ).toBeInTheDocument();
  });

  it("shows citation deleted fallback on 410 and still shows snippet", async () => {
    server.use(
      http.get(`${apiBaseUrl}/documents/:id`, () =>
        HttpResponse.json(
          { detail: { code: "citation_deleted" } },
          { status: 410 },
        ),
      ),
    );

    render([baseCitation]);

    expect(
      await screen.findByText("This file was deleted"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Rudix processes enterprise documents securely."),
    ).toBeInTheDocument();
  });

  it("shows document unavailable state on 404 and still shows snippet", async () => {
    server.use(
      http.get(`${apiBaseUrl}/documents/:id`, () =>
        HttpResponse.json({ detail: "Not found" }, { status: 404 }),
      ),
    );

    render([baseCitation]);

    expect(
      await screen.findByText("This file is no longer available"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Rudix processes enterprise documents securely."),
    ).toBeInTheDocument();
  });

  it("disables download button when document is restricted", async () => {
    server.use(
      http.get(`${apiBaseUrl}/documents/:id`, () =>
        HttpResponse.json({ detail: "Forbidden" }, { status: 403 }),
      ),
    );

    render([baseCitation]);

    await screen.findByText("You do not have access to this file");
    expect(
      screen.getByRole("button", { name: /download original/i }),
    ).toBeDisabled();
  });

  it("shows View in Documents link with document id, chunk id, snippet, and back params", async () => {
    render([baseCitation]);

    await screen.findByRole("dialog", { name: /^source: /i });

    const link = await screen.findByRole("link", {
      name: /open the file/i,
    });
    const href = link.getAttribute("href") ?? "";
    expect(href).toContain("/documents/doc-1");
    expect(href).toContain("chunk_id=chunk-1");
    expect(href).toContain("page=3");
    expect(href).toContain("back=%2Fchat");
  });

  it("emits a safe telemetry event when the external source link is opened", async () => {
    const citation: ChatCitationResponse = {
      ...baseCitation,
      source_url: "https://confluence.example.test/wiki/spaces/ENG/pages/123",
    } as unknown as ChatCitationResponse;

    render([citation]);

    await screen.findByRole("dialog", { name: /^source: /i });
    await userEvent.click(
      await screen.findByRole("link", {
        name: /open original of employee-handbook\.pdf/i,
      }),
    );

    expect(mockedTrackFeatureEvent).toHaveBeenCalledWith(
      "feature.chat.citation_preview_external_link_clicked",
      expect.objectContaining({
        surface: "app",
        featureArea: "chat",
        entityId: "doc-1",
        entityType: "citation_chunk",
        source: "citation_preview",
      }),
    );
  });

  it("calls onClose when close button is clicked", async () => {
    const onClose = vi.fn();
    render([baseCitation], 0, onClose);

    await screen.findByRole("dialog", { name: /^source: /i });
    await userEvent.click(
      screen.getByRole("button", { name: /close the source/i }),
    );
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("shows generic error with retry when chunks fetch fails with 500", async () => {
    server.use(
      http.get(`${apiBaseUrl}/documents/:id`, () =>
        HttpResponse.json({ detail: "Server error" }, { status: 500 }),
      ),
    );

    render([baseCitation]);

    expect(
      await screen.findByText(/source could not be loaded/i),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /try again/i }),
    ).toBeInTheDocument();
    expect(mockedAddFrontendBreadcrumb).toHaveBeenCalledWith(
      expect.objectContaining({
        category: "citation.preview",
        message: "feature.chat.citation_preview_load_failed",
      }),
    );
  });
});

describe("DocumentPreviewModal: cited passage", () => {
  it("asks for the passage at the citation's offsets and marks it", async () => {
    const requests: string[] = [];
    server.use(
      http.get(
        `${apiBaseUrl}/documents/:id/chunks/:chunk/passage`,
        ({ request }) => {
          requests.push(new URL(request.url).search);
          return HttpResponse.json({
            document_id: "doc-1",
            chunk_id: "chunk-1",
            filename: "Employee-Handbook.pdf",
            file_type: "txt",
            page_number: null,
            page_count: null,
            section: null,
            text: "Rudix processes enterprise documents securely.",
            highlight_start: 16,
            highlight_end: 36,
            pages: [],
            page_mark: "none",
          });
        },
      ),
    );
    render([{ ...baseCitation, start_offset: 16, end_offset: 36 }]);

    expect(
      await screen.findByText("enterprise documents", { selector: "mark" }),
    ).toBeInTheDocument();
    expect(requests).toEqual(["?start=16&end=36"]);
    expect(
      screen.getByRole("link", { name: /open the file/i }),
    ).toHaveAttribute("href", expect.stringContaining("&start=16&end=36"));
  });
});

describe("DocumentPreviewModal — multi-citation navigation", () => {
  const citationA: ChatCitationResponse = {
    ...baseCitation,
    chunk_id: "chunk-1",
    text_snippet: "First cited passage from this document.",
    page_number: 1,
  };

  const citationB: ChatCitationResponse = {
    ...baseCitation,
    chunk_id: "chunk-1",
    text_snippet: "Second cited passage from the same document.",
    page_number: 2,
  };

  it("shows citation counter when multiple citations are provided", async () => {
    render([citationA, citationB]);

    expect(await screen.findByText("Source 1 of 2")).toBeInTheDocument();
  });

  it("does not show navigation bar for a single citation", async () => {
    render([baseCitation]);

    await screen.findByRole("dialog", { name: /^source: /i });
    expect(screen.queryByText(/Source \d of \d/)).not.toBeInTheDocument();
  });

  it("previous button is disabled on the first citation", async () => {
    render([citationA, citationB], 0);

    await screen.findByText("Source 1 of 2");
    expect(
      screen.getByRole("button", { name: /previous source/i }),
    ).toBeDisabled();
  });

  it("next button is disabled on the last citation", async () => {
    render([citationA, citationB], 1);

    await screen.findByText("Source 2 of 2");
    expect(screen.getByRole("button", { name: /next source/i })).toBeDisabled();
  });

  it("navigating to next citation updates the counter and snippet", async () => {
    render([citationA, citationB], 0);

    await screen.findByText("Source 1 of 2");
    expect(
      await screen.findByText("First cited passage from this document."),
    ).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /next source/i }));

    expect(screen.getByText("Source 2 of 2")).toBeInTheDocument();
    expect(
      await screen.findByText("Second cited passage from the same document."),
    ).toBeInTheDocument();
  });

  it("navigates citations with the keyboard", async () => {
    render([citationA, citationB], 0);

    await screen.findByText("Source 1 of 2");
    const aside = document.querySelector("aside[role='dialog']")!;
    aside.dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }),
    );

    expect(await screen.findByText("Source 2 of 2")).toBeInTheDocument();
    await waitFor(() =>
      expect(
        screen.getByText("Second cited passage from the same document."),
      ).toBeInTheDocument(),
    );
  });

  it("navigating back from second citation restores first citation", async () => {
    render([citationA, citationB], 1);

    await screen.findByText("Source 2 of 2");

    await userEvent.click(
      screen.getByRole("button", { name: /previous source/i }),
    );

    expect(screen.getByText("Source 1 of 2")).toBeInTheDocument();
    expect(
      await screen.findByText("First cited passage from this document."),
    ).toBeInTheDocument();
  });
});

describe("DocumentPreviewModal — cancellation", () => {
  it("aborts the in-flight document request when unmounted", async () => {
    let aborted = false;

    server.use(
      http.get(`${apiBaseUrl}/documents/:id`, async ({ request }) => {
        request.signal.addEventListener("abort", () => {
          aborted = true;
        });
        await new Promise((resolve) => {
          setTimeout(resolve, 100);
        });
        return HttpResponse.json(mockDocumentDetail);
      }),
    );

    const { unmount } = render([baseCitation]);
    await screen.findByRole("dialog", { name: /^source: /i });
    unmount();

    await waitFor(() => {
      expect(aborted).toBe(true);
    });
  });
});
