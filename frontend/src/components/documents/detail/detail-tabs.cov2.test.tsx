import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DocumentChunksTab } from "@/components/documents/detail/DocumentChunksTab";
import { DocumentDetailTabs } from "@/components/documents/detail/DocumentDetailTabs";
import { DocumentHeaderCard } from "@/components/documents/detail/DocumentHeaderCard";
import { DocumentOverviewTab } from "@/components/documents/detail/DocumentOverviewTab";
import {
  makeCtl,
  makeDetail,
  makeMutation,
} from "@/components/documents/detail/tests/fake-ctl";

vi.mock("@/components/documents/DocumentMetadataPanel", () => ({
  DocumentMetadataPanel: ({
    documentId,
    canEdit,
  }: {
    documentId: string;
    canEdit: boolean;
  }) => <div data-testid="metadata-panel">{`${documentId}:${canEdit}`}</div>,
}));
vi.mock("@/components/documents/detail/DocumentRelationsTab", () => ({
  DocumentRelationsTab: ({ documentId }: { documentId: string }) => (
    <div data-testid="relations-tab">{documentId}</div>
  ),
}));
vi.mock("@/components/documents/DocumentVersionHistoryPanel", () => ({
  DocumentVersionHistoryPanel: ({ documentId }: { documentId: string }) => (
    <div data-testid="versions-panel">{documentId}</div>
  ),
}));
vi.mock("@/components/documents/DocumentChunkingDiagnosticsPanel", () => ({
  DocumentChunkingDiagnosticsPanel: (props: {
    canReindex: boolean;
    isReindexPending: boolean;
    chunkingIssueCount: number;
    onQueueReindex: (payload: unknown, label: string) => void;
  }) => (
    <button
      type="button"
      data-testid="chunking-panel"
      onClick={() => props.onQueueReindex({ chunk_size: 100 }, "custom")}
    >
      {`${props.canReindex}:${props.isReindexPending}:${props.chunkingIssueCount}`}
    </button>
  ),
}));
vi.mock("@/components/documents/DocumentExtractionDiagnosticsPanel", () => ({
  DocumentExtractionDiagnosticsPanel: () => (
    <div data-testid="extraction-panel" />
  ),
}));
vi.mock("@/components/documents/DocumentGraphInsightsPanel", () => ({
  DocumentGraphInsightsPanel: (props: {
    canReindex: boolean;
    isReindexPending: boolean;
    onReindexGraph: () => void;
  }) => (
    <button
      type="button"
      data-testid="graph-panel"
      onClick={props.onReindexGraph}
    >
      {`${props.canReindex}:${props.isReindexPending}`}
    </button>
  ),
}));
vi.mock("@/components/help/ContextualHelpLink", () => ({
  ContextualHelpLink: () => <span />,
}));

function chunk(over: Record<string, unknown> = {}) {
  return {
    chunk_id: "c1",
    chunk_index: 0,
    page_number: 3,
    token_count: 120,
    embedding_model: "emb-1",
    index_version: "v2",
    created_at: null,
    section_path: "Intro > Scope",
    language: "en",
    chunk_level: 2,
    source_start_offset: 5,
    source_end_offset: 50,
    text: "full text",
    text_preview: "preview text",
    ...over,
  };
}

describe("DocumentChunksTab", () => {
  it("toggles full text, shows refreshing and updates the search query", () => {
    const setIncludeFullText = vi.fn();
    const setChunksOffset = vi.fn();
    const setChunkSearchQuery = vi.fn();
    const ctl = makeCtl({
      setIncludeFullText,
      setChunksOffset,
      setChunkSearchQuery,
      chunksQuery: { isFetching: true, isLoading: false, isError: false },
    });
    render(<DocumentChunksTab ctl={ctl} />);
    expect(screen.getByText("refreshing")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox"));
    expect(setChunksOffset).toHaveBeenCalledWith(0);
    expect(setIncludeFullText).toHaveBeenCalledWith(true);
    fireEvent.change(screen.getByPlaceholderText("searchPlaceholder"), {
      target: { value: "abc" },
    });
    expect(setChunkSearchQuery).toHaveBeenCalledWith("abc");
    expect(
      screen.getByText('loadedChunkSamples{"count":0}'),
    ).toBeInTheDocument();
  });

  it("hides the full text toggle without the capability", () => {
    render(
      <DocumentChunksTab
        ctl={makeCtl({ capabilities: { canViewChunkFullText: false } })}
      />,
    );
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByText("refreshing")).toBeNull();
  });

  it("shows loading and error states with retry", () => {
    const refetch = vi.fn();
    const { rerender } = render(
      <DocumentChunksTab
        ctl={makeCtl({
          chunksQuery: { isFetching: false, isLoading: true, isError: false },
        })}
      />,
    );
    expect(screen.getByText("loadingChunks")).toBeInTheDocument();
    rerender(
      <DocumentChunksTab
        ctl={makeCtl({
          chunksQuery: {
            isFetching: false,
            isLoading: false,
            isError: true,
            error: new Error("load failed"),
            refetch,
          },
        })}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "retryChunkLoad" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("shows a status specific empty message when there are no chunks", () => {
    render(
      <DocumentChunksTab
        ctl={makeCtl({
          selectedChunks: { items: [], total: 0 },
          chunkStatus: "failed",
        })}
      />,
    );
    expect(screen.getByText("no-chunks-failed")).toBeInTheDocument();
  });

  it("shows nothing for empty chunks without a status", () => {
    render(
      <DocumentChunksTab
        ctl={makeCtl({
          selectedChunks: { items: [], total: 0 },
          chunkStatus: null,
        })}
      />,
    );
    expect(screen.queryByText("no-chunks-default")).toBeNull();
    expect(screen.queryByText("noChunkMatch")).toBeNull();
  });

  it("shows a no-match empty state when the search filters everything out", () => {
    render(
      <DocumentChunksTab
        ctl={makeCtl({
          selectedChunks: { items: [chunk()], total: 1 },
          filteredChunks: [],
        })}
      />,
    );
    expect(screen.getByText("noChunkMatch")).toBeInTheDocument();
    expect(screen.getByText("noChunkMatchDesc")).toBeInTheDocument();
    expect(
      screen.getByText('loadedChunkSample{"count":1}'),
    ).toBeInTheDocument();
  });

  it("renders chunk cards with metadata, preview text and paging", () => {
    const setChunksOffset = vi.fn();
    const items = [
      chunk(),
      chunk({
        chunk_id: "c2",
        chunk_index: 1,
        page_number: null,
        section_path: null,
        language: null,
        chunk_level: null,
        source_start_offset: null,
        text_preview: "x".repeat(500),
      }),
    ];
    render(
      <DocumentChunksTab
        ctl={makeCtl({
          selectedChunks: { items, total: 20 },
          filteredChunks: items,
          canGoPrevChunks: true,
          canGoNextChunks: true,
          setChunksOffset,
        })}
      />,
    );
    const articles = screen.getAllByRole("article");
    expect(articles).toHaveLength(2);
    expect(within(articles[0]).getByText("preview text")).toBeInTheDocument();
    expect(
      within(articles[0]).getByText('chunkSection{"path":"Intro > Scope"}'),
    ).toBeInTheDocument();
    expect(
      within(articles[0]).getByText('chunkOffsets{"start":5,"end":50}'),
    ).toBeInTheDocument();
    expect(
      within(articles[0]).getByText('chunkPage{"n":3}'),
    ).toBeInTheDocument();
    expect(
      within(articles[1]).getByText("chunkSectionNone"),
    ).toBeInTheDocument();
    expect(
      within(articles[1]).getByText('chunkPage{"n":"-"}'),
    ).toBeInTheDocument();
    expect(
      within(articles[1]).getByText('chunkLanguage{"lang":"-"}'),
    ).toBeInTheDocument();
    expect(
      within(articles[1]).getByText('chunkLevel{"n":0}'),
    ).toBeInTheDocument();
    expect(within(articles[1]).queryByText(/chunkOffsets/)).toBeNull();
    expect(
      within(articles[1]).getByText(`${"x".repeat(420)}…`),
    ).toBeInTheDocument();
    expect(
      screen.getByText('showingChunks{"shown":2,"total":20}'),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "next" }));
    expect(setChunksOffset.mock.calls[0][0](0)).toBe(8);
    fireEvent.click(screen.getByRole("button", { name: "previous" }));
    expect(setChunksOffset.mock.calls[1][0](3)).toBe(0);
    expect(setChunksOffset.mock.calls[1][0](20)).toBe(12);
  });

  it("disables paging buttons at the edges", () => {
    const items = [chunk()];
    render(
      <DocumentChunksTab
        ctl={makeCtl({
          selectedChunks: { items, total: 1 },
          filteredChunks: items,
        })}
      />,
    );
    expect(screen.getByRole("button", { name: "previous" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "next" })).toBeDisabled();
  });

  it("shows full text when requested and marks the cited chunk", () => {
    const ref = { current: null as HTMLElement | null };
    const items = [chunk(), chunk({ chunk_id: "c2", text: "" })];
    render(
      <DocumentChunksTab
        ctl={makeCtl({
          selectedChunks: { items, total: 2 },
          filteredChunks: items,
          includeFullText: true,
          highlightedChunkId: "c1",
          highlightedChunkRef: ref,
        })}
      />,
    );
    expect(screen.getByText("full text")).toBeInTheDocument();
    expect(screen.getByText("preview text")).toBeInTheDocument();
    expect(screen.getByText("citedLabel")).toBeInTheDocument();
    expect(ref.current).toBe(screen.getAllByRole("article")[0]);
    expect(screen.queryByRole("button", { name: "next" })).toBeNull();
  });
});

describe("DocumentDetailTabs", () => {
  const detail = makeDetail();

  it("renders the tab strip with the error count and switches tabs", () => {
    const setActiveTab = vi.fn();
    render(
      <DocumentDetailTabs
        ctl={makeCtl({
          activeTab: "errors",
          setActiveTab,
          errorRows: [{ key: "a" }, { key: "b" }],
          errorSummary: { critical: 1, warnings: 1 },
        })}
        detail={detail}
        currentStatus="indexed"
      />,
    );
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual([
      "tabOverview",
      "tabChunks",
      "tabErrors2",
      "tabVersions",
      "tabMetadata",
      "tabRelations",
    ]);
    expect(tabs[2]).toHaveAttribute("aria-selected", "true");
    fireEvent.click(tabs[3]);
    expect(setActiveTab).toHaveBeenCalledWith("versions");
    fireEvent.click(tabs[1]);
    expect(setActiveTab).toHaveBeenCalledWith("chunks");
    fireEvent.click(tabs[5]);
    expect(setActiveTab).toHaveBeenCalledWith("relations");
    expect(screen.getByText("errorLog")).toBeInTheDocument();
  });

  it("renders the related documents tab", () => {
    render(
      <DocumentDetailTabs
        ctl={makeCtl({ activeTab: "relations" })}
        detail={detail}
        currentStatus="indexed"
      />,
    );
    expect(screen.getByTestId("relations-tab")).toHaveTextContent("doc-1");
  });

  it("renders the overview body", () => {
    render(
      <DocumentDetailTabs
        ctl={makeCtl({ activeTab: "overview" })}
        detail={detail}
        currentStatus="indexed"
      />,
    );
    expect(screen.getByText("fileSummary")).toBeInTheDocument();
  });

  it("renders the chunks body", () => {
    render(
      <DocumentDetailTabs
        ctl={makeCtl({ activeTab: "chunks" })}
        detail={detail}
        currentStatus="indexed"
      />,
    );
    expect(screen.getByText("chunkPreviewTitle")).toBeInTheDocument();
  });

  it("renders the version history with rich text", () => {
    render(
      <DocumentDetailTabs
        ctl={makeCtl({ activeTab: "versions" })}
        detail={detail}
        currentStatus="indexed"
      />,
    );
    expect(screen.getByText("versionHistory")).toBeInTheDocument();
    expect(screen.getByText("rich-chunk")).toHaveClass("text-emerald-700");
    expect(screen.getByTestId("versions-panel")).toHaveTextContent("doc-1");
  });

  it("renders the metadata panel with edit rights from the delete capability", () => {
    render(
      <DocumentDetailTabs
        ctl={makeCtl({
          activeTab: "metadata",
          capabilities: { canDelete: false },
        })}
        detail={detail}
        currentStatus="indexed"
      />,
    );
    expect(screen.getByTestId("metadata-panel")).toHaveTextContent(
      "doc-1:false",
    );
  });
});

describe("DocumentHeaderCard", () => {
  function renderHeader(
    ctlOver: Record<string, unknown> = {},
    detailOver: Record<string, unknown> = {},
    status: "indexed" | "failed" = "indexed",
  ) {
    const ctl = makeCtl(ctlOver);
    const view = render(
      <DocumentHeaderCard
        ctl={ctl}
        detail={makeDetail(detailOver)}
        currentStatus={status}
      />,
    );
    return { ctl, ...view };
  }

  it("shows identifiers, status and graph badge, and copies values", () => {
    const copyMetadataValue = vi.fn().mockResolvedValue(undefined);
    renderHeader({
      copyMetadataValue,
      graphStatus: "completed",
      safeBackHref: "/documents?x=1",
    });
    expect(screen.getByText("report.pdf")).toBeInTheDocument();
    expect(screen.getByText("statuses.indexed")).toBeInTheDocument();
    expect(
      screen.getByText('graphStatus{"status":"graphStatuses.completed"}'),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /back/ })).toHaveAttribute(
      "href",
      "/documents?x=1",
    );
    fireEvent.click(screen.getByRole("button", { name: "copyDocumentId" }));
    expect(copyMetadataValue).toHaveBeenCalledWith("doc-1", "document-id");
    fireEvent.click(screen.getByRole("button", { name: "copyChecksum" }));
    expect(copyMetadataValue).toHaveBeenCalledWith("abc123", "checksum");
  });

  it("disables the checksum copy button and shows a dash without checksum", () => {
    renderHeader({}, { checksum: null });
    expect(screen.getByRole("button", { name: "copyChecksum" })).toBeDisabled();
    expect(screen.getByText(/checksumLabel -/)).toBeInTheDocument();
  });

  it("shows copy feedback for each field and fades it", () => {
    const { rerender, ctl } = renderHeader({
      copyFeedback: { field: "document-id", fading: false },
    });
    expect(screen.getByText("copied")).toHaveClass("opacity-100");
    rerender(
      <DocumentHeaderCard
        ctl={makeCtl({ copyFeedback: { field: "document-id", fading: true } })}
        detail={makeDetail()}
        currentStatus="indexed"
      />,
    );
    expect(screen.getByText("copied")).toHaveClass("opacity-0");
    rerender(
      <DocumentHeaderCard
        ctl={makeCtl({ copyFeedback: { field: "checksum", fading: false } })}
        detail={makeDetail()}
        currentStatus="indexed"
      />,
    );
    expect(screen.getByText("copied")).toHaveClass("opacity-100");
    rerender(
      <DocumentHeaderCard
        ctl={makeCtl({ copyFeedback: { field: "checksum", fading: true } })}
        detail={makeDetail()}
        currentStatus="indexed"
      />,
    );
    expect(screen.getByText("copied")).toHaveClass("opacity-0");
    expect(ctl).toBeDefined();
  });

  it("links to chat only for indexed documents", () => {
    const { unmount } = renderHeader({ canAskInChat: true });
    expect(screen.getByRole("link", { name: /askInChat/ })).toHaveAttribute(
      "href",
      "/chat?document_id=doc-1",
    );
    unmount();
    renderHeader({ canAskInChat: false });
    expect(screen.queryByRole("link", { name: /askInChat/ })).toBeNull();
    expect(screen.getByText("askInChat")).toBeInTheDocument();
  });

  it("links to the pipeline explorer for the document", () => {
    renderHeader();
    const href = screen
      .getByRole("link", { name: /viewPipeline/ })
      .getAttribute("href");
    expect(href).toContain("document.process");
    expect(href).toContain("doc-1");
  });

  it("hides the actions menu without capabilities", () => {
    renderHeader({ canShowMoreActions: false });
    expect(screen.queryByText("moreActions")).toBeNull();
  });

  it("queues a standard reindex and a graph reindex", () => {
    const reindexMutation = makeMutation();
    const graphReindexMutation = makeMutation();
    const setActionFeedback = vi.fn();
    const setActionRequestId = vi.fn();
    renderHeader({
      reindexMutation,
      graphReindexMutation,
      setActionFeedback,
      setActionRequestId,
    });
    fireEvent.click(screen.getByRole("button", { name: /^.*reindex$/ }));
    expect(reindexMutation.mutate).toHaveBeenCalledWith({
      label: "reindexDefaultProfile",
    });
    expect(setActionFeedback).toHaveBeenCalledWith(null);
    expect(setActionRequestId).toHaveBeenCalledWith(null);
    fireEvent.click(screen.getByRole("button", { name: /graphReindex/ }));
    expect(graphReindexMutation.mutate).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: /forceReindex/ })).toBeNull();
  });

  it("offers force reindex when allowed and disables actions while pending", () => {
    const reindexMutation = makeMutation();
    const { unmount } = renderHeader({
      reindexMutation,
      canForceReindex: true,
    });
    fireEvent.click(screen.getByRole("button", { name: /forceReindex/ }));
    expect(reindexMutation.mutate).toHaveBeenCalledWith({ force: true });
    unmount();

    renderHeader({
      reindexMutation: { isPending: true, mutate: vi.fn() },
      graphReindexMutation: { isPending: true, mutate: vi.fn() },
      canForceReindex: true,
    });
    const queueing = screen.getAllByRole("button", { name: /reindexQueueing/ });
    expect(queueing).toHaveLength(3);
    queueing.forEach((button) => expect(button).toBeDisabled());
  });

  it("disables reindex when the document cannot be reindexed", () => {
    renderHeader({ canReindex: false });
    expect(screen.getByRole("button", { name: /^.*reindex$/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: /graphReindex/ })).toBeDisabled();
  });

  it("hides reindex actions without the reindex capability", () => {
    renderHeader({
      capabilities: { canReindex: false, canDelete: true },
    });
    expect(screen.queryByRole("button", { name: /reindex/i })).toBeNull();
    expect(screen.getByRole("button", { name: /delete/ })).toBeInTheDocument();
  });

  it("confirms before deleting and respects cancellation", () => {
    const deleteMutation = makeMutation();
    const confirm = vi.spyOn(window, "confirm");
    renderHeader({ deleteMutation });
    confirm.mockReturnValueOnce(false);
    fireEvent.click(screen.getByRole("button", { name: /delete/ }));
    expect(confirm).toHaveBeenCalledWith(
      'deleteConfirm{"filename":"report.pdf"}',
    );
    expect(deleteMutation.mutate).not.toHaveBeenCalled();
    confirm.mockReturnValueOnce(true);
    fireEvent.click(screen.getByRole("button", { name: /delete/ }));
    expect(deleteMutation.mutate).toHaveBeenCalledTimes(1);
    confirm.mockRestore();
  });

  it("shows the deleting state and hides delete without the capability", () => {
    const { unmount } = renderHeader({
      deleteMutation: { isPending: true, mutate: vi.fn() },
    });
    expect(screen.getByRole("button", { name: /deleting/ })).toBeDisabled();
    unmount();
    renderHeader({ capabilities: { canReindex: true, canDelete: false } });
    expect(screen.queryByRole("button", { name: /delete/ })).toBeNull();
  });

  it("disables delete when the document cannot be deleted", () => {
    renderHeader({ canDelete: false });
    expect(screen.getByRole("button", { name: /delete/ })).toBeDisabled();
  });
});

describe("DocumentOverviewTab", () => {
  function renderOverview(
    ctlOver: Record<string, unknown> = {},
    detailOver: Record<string, unknown> = {},
  ) {
    const ctl = makeCtl({
      capabilities: { canReindex: true, canOverrideLanguage: false },
      ...ctlOver,
    });
    render(
      <DocumentOverviewTab
        ctl={ctl}
        detail={makeDetail(detailOver)}
        currentStatus="indexed"
      />,
    );
    return ctl;
  }

  it("renders file summary, indexing intelligence and the AI summary", () => {
    renderOverview({
      selectedChunks: {
        items: [{ embedding_model: "emb-9", index_version: "v7" }],
        total: 1,
      },
    });
    expect(screen.getByText("report.pdf")).toBeInTheDocument();
    expect(screen.getByText("PDF")).toBeInTheDocument();
    expect(screen.getByText("emb-9")).toBeInTheDocument();
    expect(screen.getByText("v7")).toBeInTheDocument();
    expect(screen.getByText("backendWorker")).toBeInTheDocument();
    expect(screen.queryByText("embeddingProvider")).toBeNull();
    expect(screen.queryByText("vectorDimension")).toBeNull();
    expect(screen.queryByTestId("extraction-panel")).toBeNull();
    expect(screen.queryByText("processingError")).toBeNull();
    expect(
      screen.getByText(
        'aiSummaryBody{"status":"indexed","chunks":4,"pages":"acrossPages{\\"pages\\":10}"}',
      ),
    ).toBeInTheDocument();
  });

  it("falls back to dashes and omits pages when unknown", () => {
    renderOverview(
      { selectedChunks: { items: [], total: 0 } },
      {
        page_count: null,
      },
    );
    expect(screen.getAllByText("-").length).toBeGreaterThanOrEqual(2);
    expect(
      screen.getByText(
        /aiSummaryBody\{"status":"indexed","chunks":4,"pages":""\}/,
      ),
    ).toBeInTheDocument();
  });

  it("shows provider, dimension, extraction snapshot and error details", () => {
    renderOverview(
      {},
      {
        embedding_provider_type: "openai",
        embedding_vector_dimension: 0,
        extraction_snapshot: { pages: 1 },
        error_message: "Extraction failed",
        error_details: {
          stage: "extract",
          code: "E1",
          category: "parser",
          retryable: true,
          message: "bad pdf",
        },
      },
    );
    expect(screen.getByText("openai")).toBeInTheDocument();
    expect(screen.getByText("0")).toBeInTheDocument();
    expect(screen.getByTestId("extraction-panel")).toBeInTheDocument();
    expect(screen.getByText("Extraction failed")).toBeInTheDocument();
    expect(screen.getByText("errorYes")).toBeInTheDocument();
    expect(screen.getByText("bad pdf")).toBeInTheDocument();
  });

  it("shows non-retryable errors and error messages without details", () => {
    renderOverview(
      {},
      {
        error_message: "oops",
        error_details: {
          stage: "s",
          code: "c",
          category: "k",
          retryable: false,
          message: "m",
        },
      },
    );
    expect(screen.getByText("errorNo")).toBeInTheDocument();
  });

  it("shows only the message when there are no error details", () => {
    renderOverview({}, { error_message: "oops", error_details: null });
    expect(screen.getByText("oops")).toBeInTheDocument();
    expect(screen.queryByText("errorStage")).toBeNull();
  });

  it("wires diagnostics panels to the reindex mutations", () => {
    const reindexMutation = makeMutation();
    const graphReindexMutation = makeMutation();
    const setActionFeedback = vi.fn();
    const setActionRequestId = vi.fn();
    renderOverview({
      reindexMutation,
      graphReindexMutation,
      setActionFeedback,
      setActionRequestId,
      chunkingIssueCount: 2,
    });
    expect(screen.getByTestId("chunking-panel")).toHaveTextContent(
      "true:false:2",
    );
    fireEvent.click(screen.getByTestId("chunking-panel"));
    expect(reindexMutation.mutate).toHaveBeenCalledWith({
      payload: { chunk_size: 100 },
      label: "custom",
    });
    fireEvent.click(screen.getByTestId("graph-panel"));
    expect(graphReindexMutation.mutate).toHaveBeenCalledTimes(1);
    expect(setActionFeedback).toHaveBeenCalledWith(null);
    expect(setActionRequestId).toHaveBeenCalledWith(null);
  });
});
