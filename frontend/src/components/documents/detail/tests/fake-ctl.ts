import { vi } from "vitest";

import type {
  DetailSectionProps,
  DocumentDetailController,
} from "@/components/documents/detail/useDocumentDetail";

type Params = Record<string, unknown>;

/** A translator that echoes `key` or `key{json params}` so tests can assert it. */
export function makeTd() {
  const td = (key: string, params?: Params): string =>
    params ? `${key}${JSON.stringify(params)}` : key;
  td.rich = (
    key: string,
    tags: Record<string, (chunks: string) => unknown>,
  ): unknown => {
    const first = Object.values(tags)[0];
    return [key, first ? first("rich-chunk") : null];
  };
  return td;
}

export function makeMutation() {
  return { isPending: false, mutate: vi.fn() };
}

export const noChunkMessages = {
  processing: "no-chunks-processing",
  failed: "no-chunks-failed",
  deleting: "no-chunks-deleting",
  default: "no-chunks-default",
};

/** A fully stubbed detail controller; pass overrides for the case under test. */
export function makeCtl(
  overrides: Record<string, unknown> = {},
): DocumentDetailController {
  const base: Record<string, unknown> = {
    documentId: "doc-1",
    td: makeTd(),
    noChunkMessages,
    highlightedChunkId: null,
    highlightedSnippet: null,
    capabilities: {
      canDelete: true,
      canReindex: true,
      canOverrideLanguage: true,
      canViewChunkFullText: true,
    },
    actionFeedback: null,
    setActionFeedback: vi.fn(),
    actionRequestId: null,
    setActionRequestId: vi.fn(),
    copyFeedback: null,
    copyMetadataValue: vi.fn().mockResolvedValue(undefined),
    activeTab: "overview",
    setActiveTab: vi.fn(),
    chunksOffset: 0,
    setChunksOffset: vi.fn(),
    includeFullText: false,
    setIncludeFullText: vi.fn(),
    chunkSearchQuery: "",
    setChunkSearchQuery: vi.fn(),
    langOverrideValue: "",
    setLangOverrideValue: vi.fn(),
    langOverrideOpen: false,
    setLangOverrideOpen: vi.fn(),
    ocrLangOverrideValue: "",
    setOcrLangOverrideValue: vi.fn(),
    ocrLangOverrideOpen: false,
    setOcrLangOverrideOpen: vi.fn(),
    setPreviewCitationSet: vi.fn(),
    highlightedChunk: null,
    highlightedChunkRef: { current: null },
    chunksQuery: {
      isFetching: false,
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    },
    chunkStatus: "indexed",
    selectedChunks: undefined,
    filteredChunks: [],
    canGoPrevChunks: false,
    canGoNextChunks: false,
    errorRows: [],
    errorSummary: { critical: 0, warnings: 0 },
    recommendations: [],
    deleteMutation: makeMutation(),
    reindexMutation: makeMutation(),
    graphReindexMutation: makeMutation(),
    downloadMutation: makeMutation(),
    langOverrideMutation: makeMutation(),
    ocrConfigMutation: makeMutation(),
    safeBackHref: "/documents",
    graphStatus: null,
    canDelete: true,
    canReindex: true,
    canForceReindex: false,
    canAskInChat: true,
    canShowMoreActions: true,
    canDownloadOriginal: true,
    ocrMetadata: null,
    chunkingIssueCount: 0,
  };
  return { ...base, ...overrides } as unknown as DocumentDetailController;
}

export function makeDetail(overrides: Record<string, unknown> = {}) {
  return {
    document_id: "doc-1",
    filename: "report.pdf",
    file_type: "pdf",
    status: "indexed",
    checksum: "abc123",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-02T00:00:00Z",
    chunk_count: 4,
    page_count: 10,
    error_message: null,
    error_details: null,
    language: null,
    language_confidence: null,
    language_source: null,
    ...overrides,
  } as unknown as NonNullable<DetailSectionProps["detail"]>;
}
