import type { ComponentProps } from "react";

import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CitationPreviewDrawer } from "@/components/chat/DocumentPreviewModalContent";
import { trackFeatureEvent } from "@/lib/analytics";
import { downloadDocumentFile, getDocument } from "@/lib/api/documents";
import { normalizeApiError } from "@/lib/api/errors";
import { mockDocumentDetail } from "@/test/msw/fixtures";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/analytics", () => ({
  trackFeatureEvent: vi.fn(),
}));

vi.mock("@/lib/observability", () => ({
  addFrontendBreadcrumb: vi.fn(),
  captureFrontendException: vi.fn(),
}));

vi.mock("@/lib/api/documents", () => ({
  getDocument: vi.fn(),
  downloadDocumentFile: vi.fn(),
}));

type Citation = ComponentProps<
  typeof CitationPreviewDrawer
>["citations"][number];
type Doc = Awaited<ReturnType<typeof getDocument>>;

const mockedGetDocument = vi.mocked(getDocument);
const mockedDownload = vi.mocked(downloadDocumentFile);
const mockedTrack = vi.mocked(trackFeatureEvent);

function cite(overrides: Partial<Citation> = {}): Citation {
  return {
    document_id: "doc-1",
    chunk_id: "chunk-abcdefghij",
    filename: "Handbook.pdf",
    page_number: 3,
    text_snippet: "Cited passage.",
    ...overrides,
  };
}

function doc(overrides: Partial<Doc> = {}): Doc {
  return { ...mockDocumentDetail, ...overrides };
}

function bareDoc(overrides: Partial<Doc> = {}): Doc {
  return doc({
    document_title: null,
    document_type: null,
    document_owner_id: null,
    document_owner_email: null,
    document_owner_display_name: null,
    uploaded_by_user_id: null,
    uploaded_by_user_email: null,
    uploaded_by_user_display_name: null,
    document_version_label: null,
    document_last_updated_at: null,
    document_last_indexed_at: null,
    updated_at: undefined,
    created_at: undefined,
    source_provider: null,
    source_provider_label: null,
    source_url: null,
    source_link_allowed: false,
    source_last_synced_at: null,
    source_trust_status: null,
    review_status: null,
    trust_status: null,
    language: null,
    ...overrides,
  } as unknown as Partial<Doc>);
}

function pendingDocument(): void {
  mockedGetDocument.mockImplementation(() => new Promise<Doc>(() => {}));
}

function apiError(status: number, code?: string) {
  return normalizeApiError({
    status,
    payload: code ? { error: { code } } : {},
  });
}

function renderDrawer(citations: Citation[], initialIndex?: number) {
  return renderWithProviders(
    <CitationPreviewDrawer
      citations={citations}
      initialIndex={initialIndex}
      onClose={vi.fn()}
    />,
  );
}

function field(label: string): string | null | undefined {
  return screen.getByText(label, { selector: "p" }).nextElementSibling
    ?.textContent;
}

function eventCalls(name: string) {
  return mockedTrack.mock.calls.filter(([eventName]) => eventName === name);
}

beforeEach(() => {
  mockedTrack.mockReset();
  mockedTrack.mockResolvedValue(undefined as never);
  mockedGetDocument.mockReset();
  mockedGetDocument.mockResolvedValue(doc());
  mockedDownload.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("CitationPreviewDrawer metadata fallbacks", () => {
  it.each([
    ["docx", "description", "DOCX"],
    ["txt", "article", "Plain text"],
    ["md", "article", "MD"],
  ])("labels a %s document", async (fileType, icon, label) => {
    mockedGetDocument.mockResolvedValue(
      bareDoc({ file_type: fileType as Doc["file_type"] }),
    );
    renderDrawer([cite()]);

    expect((await screen.findAllByText(label)).length).toBeGreaterThan(0);
    expect(screen.getByText(icon)).toBeInTheDocument();
  });

  it("falls back to citation values and dashes when the document is sparse", async () => {
    mockedGetDocument.mockResolvedValue(
      bareDoc({
        filename: "From-Document.txt",
        status: "quarantined" as Doc["status"],
        created_at: "2026-01-02T03:04:05Z",
      }),
    );
    renderDrawer([
      cite({
        doc_version_label: "cit-v7",
        doc_last_updated_at: "2026-02-01T00:00:00Z",
        source_last_synced_at: "2026-02-02T00:00:00Z",
        source_key: "KEY-42",
      }),
    ]);

    expect(await screen.findByText("quarantined")).toBeInTheDocument();
    expect(field("Document title")).toBe("From-Document.txt");
    expect(field("Owner")).toBe("-");
    expect(field("Version")).toBe("cit-v7");
    expect(field("Last updated")).toBe(
      new Date("2026-02-01T00:00:00Z").toLocaleString(),
    );
    expect(field("Last indexed")).toBe("-");
    expect(field("Last synced")).toBe(
      new Date("2026-02-02T00:00:00Z").toLocaleString(),
    );
    expect(field("Connector")).toBe("Uploaded file");
    expect(field("Trust")).toBe("-");
    expect(screen.getByTitle("KEY-42")).toBeInTheDocument();
    expect(screen.getByText(/^Indexed: /)).toBeInTheDocument();
  });

  it("uses the owner id and the document updated_at as last resorts", async () => {
    mockedGetDocument.mockResolvedValue(
      bareDoc({
        uploaded_by_user_id: "uploader-9",
        updated_at: "2026-03-01T00:00:00Z",
      }),
    );
    renderDrawer([cite()]);

    await waitFor(() => expect(field("Owner")).toBe("uploader-9"));
    expect(field("Last updated")).toBe(
      new Date("2026-03-01T00:00:00Z").toLocaleString(),
    );
    expect(field("Version")).toBe("-");
  });

  it("returns the raw value when a date cannot be formatted", () => {
    pendingDocument();
    vi.spyOn(Date.prototype, "toLocaleString").mockImplementation(() => {
      throw new RangeError("bad locale");
    });
    renderDrawer([cite({ doc_last_updated_at: "raw-date" })]);

    expect(field("Last updated")).toBe("raw-date");
  });

  it.each([
    [{ rerank_score: Number.NaN }, "Rerank: -"],
    [{ similarity_score: 0.5 }, "Similarity: 0.500"],
    [{ score: 0.9 }, "Score: 0.900"],
  ])("shows the best available score for %o", (overrides, expected) => {
    pendingDocument();
    renderDrawer([cite(overrides)]);

    expect(screen.getByText(expected)).toBeInTheDocument();
  });

  it("renders an unavailable preview when there are no citations", () => {
    renderDrawer([]);

    expect(
      screen.getByRole("dialog", { name: "Citation preview: Document" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Citation unavailable")).toBeInTheDocument();
    expect(screen.getByText("Document link unavailable.")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /copy source link/i }),
    ).toBeDisabled();
    expect(
      screen.getByRole("button", { name: /download original/i }),
    ).toBeDisabled();
    expect(mockedGetDocument).not.toHaveBeenCalled();
    expect(mockedTrack).not.toHaveBeenCalled();
  });

  it("reports a missing document id only once per citation", () => {
    const missing = cite({
      document_id: "",
      chunk_id: null,
      page_number: null,
    });
    const view = renderDrawer([missing]);
    view.rerender(
      <CitationPreviewDrawer citations={[{ ...missing }]} onClose={vi.fn()} />,
    );

    const calls = eventCalls("feature.chat.citation_preview_source_missing");
    expect(calls).toHaveLength(1);
    expect(calls[0][1]).toMatchObject({
      status: "missing_document_id",
      entityType: "citation",
    });
  });

  it("limits the preview to twelve citations and clamps the start index", () => {
    pendingDocument();
    const many = Array.from({ length: 13 }, (_, index) =>
      cite({ chunk_id: `chunk-${index}` }),
    );
    renderDrawer(many, 20);

    expect(screen.getByText("Citation 12 of 12")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Showing the first 12 citations to keep the preview responsive.",
      ),
    ).toBeInTheDocument();
  });

  it("moves with Home, End and the arrow keys and stops at the edges", () => {
    pendingDocument();
    renderDrawer([
      cite({ chunk_id: "a" }),
      cite({ chunk_id: "b" }),
      cite({ chunk_id: "c" }),
    ]);
    const dialog = screen.getByRole("dialog");
    const press = (key: string) => fireEvent.keyDown(dialog, { key });

    press("ArrowLeft");
    expect(screen.getByText("Citation 1 of 3")).toBeInTheDocument();
    press("End");
    expect(screen.getByText("Citation 3 of 3")).toBeInTheDocument();
    press("ArrowRight");
    expect(screen.getByText("Citation 3 of 3")).toBeInTheDocument();
    press("ArrowLeft");
    expect(screen.getByText("Citation 2 of 3")).toBeInTheDocument();
    press("Home");
    expect(screen.getByText("Citation 1 of 3")).toBeInTheDocument();
  });

  it("does not report the same citation as opened twice", () => {
    pendingDocument();
    mockedTrack.mockRejectedValue(new Error("telemetry down"));
    const view = renderDrawer([cite()]);
    view.rerender(
      <CitationPreviewDrawer citations={[cite()]} onClose={vi.fn()} />,
    );

    expect(eventCalls("feature.chat.citation_preview_opened")).toHaveLength(1);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});

describe("CitationPreviewDrawer error states", () => {
  it.each([
    [403, undefined, "Access restricted", "permission_denied", "forbidden"],
    [404, undefined, "Document unavailable", "source_missing", "missing"],
    [410, "citation_deleted", "Citation deleted", "source_missing", "deleted"],
    [
      500,
      undefined,
      "Failed to load citation metadata.",
      "load_failed",
      "500:unknown_error",
    ],
  ])(
    "handles %s without an excerpt and reports it once",
    async (status, code, title, event, eventStatus) => {
      mockedGetDocument.mockRejectedValue(apiError(status, code));
      const citation = cite({
        text_snippet: null,
        page_number: null,
        chunk_id: null,
      });
      const view = renderDrawer([citation]);

      expect(await screen.findByText(title)).toBeInTheDocument();
      expect(screen.queryByText("Cited excerpt")).not.toBeInTheDocument();
      view.rerender(
        <CitationPreviewDrawer
          citations={[{ ...citation }]}
          onClose={vi.fn()}
        />,
      );

      const calls = eventCalls(`feature.chat.citation_preview_${event}`);
      expect(calls).toHaveLength(1);
      expect(calls[0][1]).toMatchObject({
        status: eventStatus,
        entityType: "citation",
      });
    },
  );

  it.each([
    ["citation_stale", "Citation re-indexed"],
    ["citation_not_indexed", "Citation not indexed yet"],
  ])("retries from the %s fallback", async (code, title) => {
    mockedGetDocument.mockRejectedValue(apiError(409, code));
    renderDrawer([cite({ text_snippet: "" })]);

    expect(await screen.findByText(title)).toBeInTheDocument();
    expect(screen.queryByText("Cited excerpt")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(mockedGetDocument).toHaveBeenCalledTimes(2));
  });

  it("recovers from an unexpected failure when retried", async () => {
    mockedGetDocument.mockRejectedValueOnce(new Error("boom"));
    renderDrawer([cite()]);

    expect(
      await screen.findByText("Failed to load citation metadata."),
    ).toBeInTheDocument();
    expect(
      eventCalls("feature.chat.citation_preview_load_failed")[0][1],
    ).toMatchObject({ status: "unknown_error" });
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    await waitFor(() =>
      expect(
        screen.queryByText("Failed to load citation metadata."),
      ).not.toBeInTheDocument(),
    );
  });
});

describe("CitationPreviewDrawer content and actions", () => {
  it("explains that page rendering is unavailable without a snippet", async () => {
    renderDrawer([
      cite({ text_snippet: null, page_number: null, chunk_id: null }),
    ]);

    expect(
      await screen.findByText(
        "Exact page rendering is not available for this source.",
      ),
    ).toBeInTheDocument();
  });

  it.each([
    [{ table_col_count: 3 }, "Table extraction (? rows × 3 columns)"],
    [{ table_row_count: 4 }, "Table extraction (4 rows × ? columns)"],
    [{ table_headers: ["Name", "Owner"] }, "Headers: Name, Owner"],
  ])("describes table evidence for %o", async (overrides, expected) => {
    renderDrawer([cite({ is_table_chunk: true, ...overrides })]);

    const title = await screen.findByText("Table evidence");
    expect(title.parentElement).toHaveTextContent(expected);
  });

  it("copies the in-app link and resets the copied label", async () => {
    pendingDocument();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    renderDrawer([cite({ chunk_id: "chunk-1", page_number: null })]);

    fireEvent.click(screen.getByRole("button", { name: /copy source link/i }));

    expect(
      await screen.findByRole("button", { name: /copied/i }),
    ).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith(
      "/documents/doc-1?chunk_id=chunk-1&back=%2Fchat",
    );
    expect(
      await screen.findByRole(
        "button",
        { name: /copy source link/i },
        { timeout: 3000 },
      ),
    ).toBeInTheDocument();
  });

  it.each([
    ["Handbook.pdf", "Handbook.pdf"],
    ["   ", "document-doc-1"],
  ])("downloads the original named from %j", async (filename, expected) => {
    pendingDocument();
    mockedDownload.mockResolvedValue(new Blob(["x"]));
    const createObjectURL = vi.fn(() => "blob:preview");
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const names: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      names.push(this.download);
    });
    renderDrawer([cite({ filename })]);

    fireEvent.click(screen.getByRole("button", { name: /download original/i }));

    await waitFor(() =>
      expect(revokeObjectURL).toHaveBeenCalledWith("blob:preview"),
    );
    expect(mockedDownload).toHaveBeenCalledWith("doc-1");
    expect(names).toEqual([expected]);
  });

  it("falls back to the citation source URL and reports a generic source", async () => {
    mockedGetDocument.mockResolvedValue(bareDoc({ source_link_allowed: true }));
    renderDrawer([
      cite({
        chunk_id: null,
        page_number: null,
        source_url: "https://source.example.test/a",
      }),
    ]);

    const link = await screen.findByRole("link", { name: /open source for/i });
    expect(link).toHaveAttribute("href", "https://source.example.test/a");
    link.addEventListener("click", (event) => event.preventDefault());
    fireEvent.click(link);

    expect(
      eventCalls("feature.chat.citation_preview_external_link_clicked")[0][1],
    ).toMatchObject({ status: "source", entityType: "citation" });
  });

  it("does not mention connector access for plain uploads", async () => {
    mockedGetDocument.mockResolvedValue(bareDoc({ source_provider: "upload" }));
    renderDrawer([cite()]);

    await waitFor(() => expect(field("Connector")).toBe("upload"));
    expect(
      screen.queryByText(
        "Connector source link is not available for your access level.",
      ),
    ).not.toBeInTheDocument();
  });
});
