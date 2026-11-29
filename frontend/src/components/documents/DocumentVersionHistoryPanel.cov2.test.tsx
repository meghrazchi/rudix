import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentVersionHistoryPanel } from "@/components/documents/DocumentVersionHistoryPanel";

const getDocumentVersions = vi.fn();

vi.mock("@/lib/api/documents", () => ({
  getDocumentVersions: (...a: unknown[]) => getDocumentVersions(...a),
}));

function version(n: number, overrides: Record<string, unknown> = {}) {
  return {
    version_id: `ver-${n}`,
    document_id: "doc-abc",
    version_number: n,
    change_reason: "initial_upload",
    content_hash: null,
    chunking_profile_snapshot: null,
    embedding_model: null,
    index_version: null,
    filename: null,
    page_count: null,
    chunk_count: null,
    status: "indexed",
    indexed_at: null,
    is_current: false,
    source_updated_at: null,
    created_at: "2026-06-24T10:00:00Z",
    ...overrides,
  };
}

function renderPanel() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <DocumentVersionHistoryPanel documentId="doc-abc" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  getDocumentVersions.mockReset();
});

describe("DocumentVersionHistoryPanel", () => {
  it("shows a loading state", () => {
    getDocumentVersions.mockReturnValue(new Promise(() => undefined));
    renderPanel();
    expect(screen.getByText("Loading version history…")).toBeInTheDocument();
  });

  it("shows an error and retries", async () => {
    getDocumentVersions.mockRejectedValueOnce(new Error("nope"));
    renderPanel();
    const retry = await screen.findByRole("button", {
      name: /retry|try again/i,
    });
    getDocumentVersions.mockResolvedValue({ items: [version(1)], total: 1 });
    fireEvent.click(retry);
    expect(await screen.findByLabelText("Version 1")).toBeInTheDocument();
    expect(getDocumentVersions).toHaveBeenCalledTimes(2);
  });

  it("shows the empty state", async () => {
    getDocumentVersions.mockResolvedValue({ items: [], total: 0 });
    renderPanel();
    expect(
      await screen.findByText("No version history yet."),
    ).toBeInTheDocument();
  });

  it("treats a missing items list as empty", async () => {
    getDocumentVersions.mockResolvedValue({});
    renderPanel();
    expect(
      await screen.findByText("No version history yet."),
    ).toBeInTheDocument();
  });

  it("renders optional fields, change reasons and statuses", async () => {
    getDocumentVersions.mockResolvedValue({
      items: [
        version(1, {
          change_reason: "content_update",
          status: "processing",
          indexed_at: "2026-06-25T10:00:00Z",
          filename: "report.pdf",
          page_count: 0,
          chunk_count: 12,
          content_hash: "abcdef0123456789",
          embedding_model: "embed-x",
          index_version: "v3",
          chunking_profile_snapshot: { strategy: "semantic" },
          source_updated_at: "2026-06-20T10:00:00Z",
          is_current: true,
        }),
        version(2, { change_reason: "connector_sync", status: "failed" }),
        version(3, { change_reason: "reindex", status: "queued" }),
        version(4, { change_reason: "tombstone" }),
        version(5, { change_reason: "metadata_update" }),
        version(6, { change_reason: "custom_reason" }),
      ],
      total: 6,
    });
    renderPanel();
    expect(await screen.findByText("6 versions recorded")).toBeInTheDocument();
    expect(screen.getByText("active")).toBeInTheDocument();
    expect(screen.getByText("Content update")).toBeInTheDocument();
    expect(screen.getByText("Connector sync")).toBeInTheDocument();
    expect(screen.getByText("Re-indexed")).toBeInTheDocument();
    expect(screen.getByText("Tombstoned")).toBeInTheDocument();
    expect(screen.getByText("Metadata update")).toBeInTheDocument();
    expect(screen.getByText("custom reason")).toBeInTheDocument();
    expect(screen.getByText("processing")).toBeInTheDocument();
    expect(screen.getByText("failed")).toBeInTheDocument();
    expect(screen.getByText("queued")).toBeInTheDocument();
    const card = screen.getByLabelText("Version 1");
    expect(card).toHaveTextContent("report.pdf");
    expect(card).toHaveTextContent("Pages0");
    expect(card).toHaveTextContent("Chunks12");
    expect(card).toHaveTextContent("abcdef012345…");
    expect(card).toHaveTextContent("embed-x");
    expect(card).toHaveTextContent("v3");
    expect(card).toHaveTextContent("semantic");
    expect(card).toHaveTextContent("Source updated");
    expect(card).toHaveTextContent("Indexed at");
    expect(screen.getByText("abcdef012345…")).toHaveAttribute(
      "title",
      "abcdef0123456789",
    );
    const bare = screen.getByLabelText("Version 2");
    expect(bare).not.toHaveTextContent("Filename");
    expect(bare).not.toHaveTextContent("Content hash");
    expect(bare).not.toHaveTextContent("Pages");
    expect(bare).not.toHaveTextContent("Chunking strategy");
  });

  it("uses the singular for one version and handles bad dates", async () => {
    getDocumentVersions.mockResolvedValue({
      items: [version(1, { created_at: "" })],
      total: 1,
    });
    renderPanel();
    expect(await screen.findByText("1 version recorded")).toBeInTheDocument();
    expect(screen.getByLabelText("Version 1")).toHaveTextContent("Created-");
  });

  it("falls back to the raw value when date formatting throws", async () => {
    const spy = vi
      .spyOn(Date.prototype, "toLocaleString")
      .mockImplementation(() => {
        throw new Error("bad locale");
      });
    getDocumentVersions.mockResolvedValue({
      items: [version(1, { created_at: "raw-date" })],
      total: 1,
    });
    renderPanel();
    expect(await screen.findByLabelText("Version 1")).toHaveTextContent(
      "Createdraw-date",
    );
    spy.mockRestore();
  });
});
