import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useDocumentsPage } from "@/components/documents/list/useDocumentsPage";

const mocks = vi.hoisted(() => ({
  searchParams: new URLSearchParams(),
  listOptions: [] as Array<Record<string, unknown>>,
  list: {} as Record<string, unknown>,
  rowMutations: {} as Record<string, unknown>,
  trackFeatureEvent: vi.fn(),
  trackActivationEvent: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => mocks.searchParams,
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));
vi.mock("@/lib/analytics", () => ({
  trackFeatureEvent: (...a: unknown[]) => mocks.trackFeatureEvent(...a),
  trackActivationEvent: (...a: unknown[]) => mocks.trackActivationEvent(...a),
}));
vi.mock("@/lib/use-document-status-polling", () => ({
  useDocumentStatusPolling: () => ({ data: undefined, error: null }),
}));
vi.mock("@/components/documents/list/useDocumentsList", () => ({
  useDocumentsList: (options: Record<string, unknown>) => {
    mocks.listOptions.push(options);
    return mocks.list;
  },
}));
vi.mock("@/components/documents/list/useIndexingStatusSummary", () => ({
  useIndexingStatusSummary: () => ({ data: undefined }),
}));
vi.mock("@/components/documents/list/useDocumentRowMutations", () => ({
  useDocumentRowMutations: () => mocks.rowMutations,
}));
vi.mock("@/components/documents/list/useDocumentUploads", () => ({
  useDocumentUploads: () => ({ isUploadModalOpen: false }),
}));
vi.mock("@/components/documents/list/useAssignCollections", () => ({
  useAssignCollections: () => ({}),
}));
vi.mock("@/components/documents/list/useReindexAll", () => ({
  useReindexAll: () => ({}),
}));

const idle = { isPending: false, variables: undefined };

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const renderPageHook = () => renderHook(() => useDocumentsPage(), { wrapper });

beforeEach(() => {
  vi.clearAllMocks();
  mocks.searchParams = new URLSearchParams();
  mocks.listOptions = [];
  mocks.list = {
    documentsQuery: { data: { items: [] }, error: null },
    cursorMode: false,
    documents: [],
    total: 0,
  };
  mocks.rowMutations = {
    deleteMutation: idle,
    bulkDeleteMutation: idle,
    reindexMutation: idle,
    downloadMutation: idle,
  };
});

describe("useDocumentsPage filters", () => {
  it("omits 'all' filters from the list request and the back link", () => {
    const { result } = renderPageHook();
    expect(mocks.listOptions.at(-1)).toMatchObject({
      status: undefined,
      freshness: undefined,
      quality_state: undefined,
      file_type: undefined,
      search: undefined,
      offset: 0,
    });
    expect(result.current.currentListHref).toBe(
      "/documents?sort_by=created_at&sort_order=desc",
    );
  });

  it("sends chosen filters and keeps them in the back link", () => {
    mocks.searchParams = new URLSearchParams(
      "freshness=stale&quality_state=draft&status=failed&offset=40&sort_by=filename",
    );
    const { result } = renderPageHook();

    act(() => result.current.setFileTypeFilter("pdf"));

    expect(mocks.listOptions.at(-1)).toMatchObject({
      status: "failed",
      freshness: "stale",
      quality_state: "draft",
      file_type: "pdf",
      offset: 40,
    });
    expect(result.current.currentListHref).toBe(
      "/documents?status=failed&freshness=stale&quality_state=draft&sort_by=filename&sort_order=desc&offset=40",
    );
    expect(result.current.currentPage).toBe(3);
    expect(result.current.canGoPrevDocuments).toBe(true);
  });
});

describe("useDocumentsPage empty library and filters", () => {
  it("tells an empty library from an empty result and clears filters", () => {
    mocks.searchParams = new URLSearchParams(
      "status=failed&freshness=stale&quality_state=draft&offset=40",
    );
    mocks.list = {
      ...mocks.list,
      documentsQuery: { data: { items: [] }, error: null, isSuccess: true },
    };
    const { result } = renderPageHook();
    expect(result.current.isFiltered).toBe(true);
    expect(result.current.isLibraryEmpty).toBe(false);

    act(() => result.current.clearFilters());

    expect(result.current.isFiltered).toBe(false);
    expect(result.current.isLibraryEmpty).toBe(true);
    expect(result.current.offset).toBe(0);
  });

  it("opens the details of the inspected document from its first chunk", () => {
    const { result } = renderPageHook();
    expect(result.current.isInspectOpen).toBe(false);
    act(() => {
      result.current.setChunksOffset(8);
      result.current.setActionFeedback("old");
    });
    act(() => result.current.inspectDocument("d-7"));
    expect(result.current).toMatchObject({
      isInspectOpen: true,
      selectedDocumentId: "d-7",
      chunksOffset: 0,
      actionFeedback: null,
      actionRequestId: null,
    });
  });
});

describe("useDocumentsPage restored page", () => {
  it("keeps the offset from the URL after the search debounce", () => {
    vi.useFakeTimers();
    try {
      mocks.searchParams = new URLSearchParams("sort_by=filename&offset=40");
      const { result } = renderPageHook();
      expect(result.current.offset).toBe(40);
      act(() => {
        vi.advanceTimersByTime(300);
      });
      expect(result.current.offset).toBe(40);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("useDocumentsPage search", () => {
  it("returns to the first page once a new search is applied", () => {
    vi.useFakeTimers();
    try {
      mocks.searchParams = new URLSearchParams("offset=40");
      const { result } = renderPageHook();
      act(() => result.current.setFilenameSearch("plan"));
      expect(result.current.offset).toBe(40);
      act(() => {
        vi.advanceTimersByTime(300);
      });
      expect(result.current.offset).toBe(0);
      expect(mocks.listOptions.at(-1)).toMatchObject({ search: "plan" });
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("useDocumentsPage derived state", () => {
  it("has no next page when the total is unknown", () => {
    mocks.list = { ...mocks.list, total: null };
    const { result } = renderPageHook();
    expect(result.current.canGoNextDocuments).toBe(false);
    expect(result.current.totalDocumentsCount).toBe(0);
    expect(mocks.trackFeatureEvent).not.toHaveBeenCalled();
  });

  it("reports which document each pending action targets", () => {
    mocks.rowMutations = {
      deleteMutation: { isPending: true, variables: "d-del" },
      bulkDeleteMutation: { isPending: true },
      reindexMutation: { isPending: true, variables: "d-re" },
      downloadMutation: {
        isPending: true,
        variables: { documentId: "d-dl", filename: "a.pdf" },
      },
    };
    const { result } = renderPageHook();
    expect(result.current.pendingDeleteDocumentId).toBe("d-del");
    expect(result.current.pendingReindexDocumentId).toBe("d-re");
    expect(result.current.pendingDownloadDocumentId).toBe("d-dl");
    expect(result.current.isBulkDeleting).toBe(true);
  });

  it("counts visible statuses and tracks them without a summary", () => {
    mocks.list = {
      ...mocks.list,
      documents: [
        { document_id: "a", status: "uploaded" },
        { document_id: "b", status: "indexed" },
        { document_id: "c", status: "failed" },
        { document_id: "d", status: "deleted" },
      ],
      total: 44,
    };
    const { result } = renderPageHook();

    expect(result.current.reindexAllEligibleCount).toBe(2);
    expect(result.current.selectableDocumentIds).toEqual(["a", "b", "c"]);
    expect(result.current.canGoNextDocuments).toBe(true);
    expect(mocks.trackFeatureEvent).toHaveBeenCalledWith(
      "feature.documents.uploaded",
      expect.objectContaining({ count: 1 }),
    );
    expect(mocks.trackActivationEvent).toHaveBeenCalledWith(
      "activation.first_indexed_document",
      expect.objectContaining({ count: 1 }),
    );
  });
});
