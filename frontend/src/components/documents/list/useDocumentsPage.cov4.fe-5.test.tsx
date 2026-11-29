import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { useDocumentsPage } from "@/components/documents/list/useDocumentsPage";

const mocks = vi.hoisted(() => ({
  getDocument: vi.fn(),
  getDocumentChunks: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));
vi.mock("@/lib/analytics", () => ({
  trackFeatureEvent: vi.fn(),
  trackActivationEvent: vi.fn(),
}));
vi.mock("@/lib/api/documents", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/documents")>()),
  getDocument: (...a: unknown[]) => mocks.getDocument(...a),
  getDocumentChunks: (...a: unknown[]) => mocks.getDocumentChunks(...a),
}));
vi.mock("@/lib/use-document-status-polling", () => ({
  useDocumentStatusPolling: () => ({ data: undefined, error: null }),
}));
vi.mock("@/components/documents/list/useDocumentsList", () => ({
  useDocumentsList: () => ({
    documentsQuery: { data: { items: [] }, error: null },
    cursorMode: false,
    documents: [],
    total: 0,
  }),
}));
vi.mock("@/components/documents/list/useIndexingStatusSummary", () => ({
  useIndexingStatusSummary: () => ({ data: undefined }),
}));
vi.mock("@/components/documents/list/useDocumentRowMutations", () => {
  const idle = { isPending: false, variables: undefined };
  return {
    useDocumentRowMutations: () => ({
      deleteMutation: idle,
      bulkDeleteMutation: idle,
      reindexMutation: idle,
      downloadMutation: idle,
    }),
  };
});
vi.mock("@/components/documents/list/useDocumentUploads", () => ({
  useDocumentUploads: () => ({ isUploadModalOpen: false }),
}));
vi.mock("@/components/documents/list/useAssignCollections", () => ({
  useAssignCollections: () => ({}),
}));
vi.mock("@/components/documents/list/useReindexAll", () => ({
  useReindexAll: () => ({}),
}));

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("useDocumentsPage without a selection", () => {
  it("only requests detail and chunks on an explicit refetch, with no id", async () => {
    mocks.getDocument.mockRejectedValue(new Error("missing id"));
    mocks.getDocumentChunks.mockRejectedValue(new Error("missing id"));
    const { result } = renderHook(() => useDocumentsPage(), { wrapper });
    expect(mocks.getDocument).not.toHaveBeenCalled();
    expect(mocks.getDocumentChunks).not.toHaveBeenCalled();

    await act(async () => {
      await result.current.detailQuery.refetch();
      await result.current.chunksQuery.refetch();
    });

    expect(mocks.getDocument).toHaveBeenCalledWith("");
    expect(mocks.getDocumentChunks).toHaveBeenCalledWith(
      "",
      expect.objectContaining({ offset: 0, include_full_text: false }),
    );
  });
});
