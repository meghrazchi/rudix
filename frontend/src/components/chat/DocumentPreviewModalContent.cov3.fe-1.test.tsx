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
  return screen.queryByText(label, { selector: "dt" })?.nextElementSibling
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

  it("falls back to citation values and leaves out the rest when the document is sparse", async () => {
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

    expect(await screen.findByText("About this file")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "From-Document.txt" }),
    ).toBeInTheDocument();
    expect(field("Owner")).toBeUndefined();
    expect(field("Version")).toBe("cit-v7");
    expect(field("Last updated")).toBe(
      new Date("2026-02-01T00:00:00Z").toLocaleString(),
    );
    expect(field("Last synced")).toBe(
      new Date("2026-02-02T00:00:00Z").toLocaleString(),
    );
    expect(screen.queryByText("quarantined")).toBeNull();
    expect(screen.queryByText("KEY-42")).toBeNull();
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
    expect(field("Version")).toBeUndefined();
  });

  it("returns the raw value when a date cannot be formatted", async () => {
    mockedGetDocument.mockResolvedValue(bareDoc());
    vi.spyOn(Date.prototype, "toLocaleString").mockImplementation(() => {
      throw new RangeError("bad locale");
    });
    renderDrawer([cite({ doc_last_updated_at: "raw-date" })]);

    await waitFor(() => expect(field("Last updated")).toBe("raw-date"));
  });

  it("renders an unavailable preview when there are no citations", () => {
    renderDrawer([]);

    expect(
      screen.getByRole("dialog", { name: "Source: Document" }),
    ).toBeInTheDocument();
    expect(screen.getByText("This source cannot be shown")).toBeInTheDocument();
    expect(
      screen.getByText("The file cannot be opened from here."),
    ).toBeInTheDocument();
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

  it("opens any citation of a long list and clamps the start index", () => {
    pendingDocument();
    const many = Array.from({ length: 13 }, (_, index) =>
      cite({ chunk_id: `chunk-${index}` }),
    );
    renderDrawer(many, 20);

    expect(screen.getByText("Source 13 of 13")).toBeInTheDocument();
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
    expect(screen.getByText("Source 1 of 3")).toBeInTheDocument();
    press("End");
    expect(screen.getByText("Source 3 of 3")).toBeInTheDocument();
    press("ArrowRight");
    expect(screen.getByText("Source 3 of 3")).toBeInTheDocument();
    press("ArrowLeft");
    expect(screen.getByText("Source 2 of 3")).toBeInTheDocument();
    press("Home");
    expect(screen.getByText("Source 1 of 3")).toBeInTheDocument();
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
    [
      403,
      undefined,
      "You do not have access to this file",
      "permission_denied",
      "forbidden",
    ],
    [
      404,
      undefined,
      "This file is no longer available",
      "source_missing",
      "missing",
    ],
    [
      410,
      "citation_deleted",
      "This file was deleted",
      "source_missing",
      "deleted",
    ],
    [
      500,
      undefined,
      "The source could not be loaded.",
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
      expect(screen.queryByText("The cited sentence")).not.toBeInTheDocument();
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
    ["citation_stale", "This file has changed"],
    ["citation_not_indexed", "This file is still being read"],
  ])("retries from the %s fallback", async (code, title) => {
    mockedGetDocument.mockRejectedValue(apiError(409, code));
    renderDrawer([cite({ text_snippet: "" })]);

    expect(await screen.findByText(title)).toBeInTheDocument();
    expect(screen.queryByText("The cited sentence")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(mockedGetDocument).toHaveBeenCalledTimes(2));
  });

  it("recovers from an unexpected failure when retried", async () => {
    mockedGetDocument.mockRejectedValueOnce(new Error("boom"));
    renderDrawer([cite()]);

    expect(
      await screen.findByText("The source could not be loaded."),
    ).toBeInTheDocument();
    expect(
      eventCalls("feature.chat.citation_preview_load_failed")[0][1],
    ).toMatchObject({ status: "unknown_error" });
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    await waitFor(() =>
      expect(
        screen.queryByText("The source could not be loaded."),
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
      await screen.findByText("The place in the file cannot be shown."),
    ).toBeInTheDocument();
  });

  it.each([
    [{ table_col_count: 3 }, "Table (? rows × 3 columns)"],
    [{ table_row_count: 4 }, "Table (4 rows × ? columns)"],
    [{ table_headers: ["Name", "Owner"] }, "Columns: Name, Owner"],
  ])("describes table evidence for %o", async (overrides, expected) => {
    renderDrawer([cite({ is_table_chunk: true, ...overrides })]);

    const title = await screen.findByText("From a table");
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

    const link = await screen.findByRole("link", { name: /open original of/i });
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

    expect(await screen.findByText("upload")).toBeInTheDocument();
    expect(
      screen.queryByText("You do not have access to the original."),
    ).not.toBeInTheDocument();
  });
});
