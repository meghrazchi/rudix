import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const listDocuments = vi.fn();
const reindexDocument = vi.fn();
const invalidateAfterMutation = vi.fn();
const setDocumentCollections = vi.fn();
const getDocumentCollections = vi.fn();
const listCollections = vi.fn();

vi.mock("@/lib/api/documents", () => ({
  listDocuments: (...a: unknown[]) => listDocuments(...a),
  reindexDocument: (...a: unknown[]) => reindexDocument(...a),
}));
vi.mock("@/lib/api/collections", () => ({
  listCollections: (...a: unknown[]) => listCollections(...a),
  getDocumentCollections: (...a: unknown[]) => getDocumentCollections(...a),
  setDocumentCollections: (...a: unknown[]) => setDocumentCollections(...a),
}));
vi.mock("@/lib/api/query", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/query")>();
  return {
    ...actual,
    invalidateAfterMutation: (...a: unknown[]) => invalidateAfterMutation(...a),
  };
});

import { useAssignCollections } from "./useAssignCollections";
import { useDocumentsList } from "./useDocumentsList";
import { useIndexingStatusSummary } from "./useIndexingStatusSummary";
import { useReindexAll } from "./useReindexAll";

function makeWrapper() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
  };
}

const tp = ((key: string, values?: Record<string, unknown>) =>
  values ? `${key}:${JSON.stringify(values)}` : key) as never;

beforeEach(() => {
  listDocuments.mockReset();
  reindexDocument.mockReset();
  invalidateAfterMutation.mockReset();
  setDocumentCollections.mockReset();
  getDocumentCollections.mockReset();
  listCollections.mockReset();
});

describe("useReindexAll", () => {
  function setup(canReindex = true) {
    const args = {
      tp,
      capabilities: { canReindex },
      setSelectedDocumentId: vi.fn(),
      setActionFeedback: vi.fn(),
      setActionRequestId: vi.fn(),
    };
    const hook = renderHook(() => useReindexAll(args), {
      wrapper: makeWrapper(),
    });
    return { args, hook };
  }

  it("does nothing without the reindex capability", async () => {
    const { args, hook } = setup(false);
    await act(() => hook.result.current.handleReindexAllNonIndexedDocuments());
    expect(listDocuments).not.toHaveBeenCalled();
    expect(args.setActionFeedback).not.toHaveBeenCalled();
  });

  it("reports when there are no eligible documents", async () => {
    listDocuments.mockResolvedValue({ items: [], total: 0 });
    const { args, hook } = setup();
    await act(() => hook.result.current.handleReindexAllNonIndexedDocuments());
    expect(listDocuments).toHaveBeenCalledWith(
      expect.objectContaining({ status: "uploaded", limit: 200 }),
    );
    expect(listDocuments).toHaveBeenCalledWith(
      expect.objectContaining({ status: "failed" }),
    );
    expect(args.setActionFeedback).toHaveBeenLastCalledWith(
      "feedbackReindexNoEligible",
    );
    expect(reindexDocument).not.toHaveBeenCalled();
    expect(hook.result.current.isReindexAllPending).toBe(false);
  });

  it("pages through results and queues every eligible document", async () => {
    listDocuments.mockImplementation(
      async (opts: { status: string; offset: number }) => {
        if (opts.status === "uploaded" && opts.offset === 0) {
          return {
            items: [
              { document_id: "u1", status: "uploaded" },
              { document_id: "i1", status: "indexed" },
            ],
            total: 3,
          };
        }
        if (opts.status === "uploaded") {
          return {
            items: [{ document_id: "u2", status: "uploaded" }],
            total: 3,
          };
        }
        return { items: [{ document_id: "f1", status: "failed" }] };
      },
    );
    reindexDocument.mockResolvedValue({});
    const { args, hook } = setup();
    await act(() => hook.result.current.handleReindexAllNonIndexedDocuments());
    expect(reindexDocument.mock.calls.map((c) => c[0])).toEqual([
      "u1",
      "u2",
      "f1",
    ]);
    expect(args.setActionFeedback).toHaveBeenLastCalledWith(
      'feedbackReindexQueued:{"count":3}',
    );
    expect(args.setSelectedDocumentId).toHaveBeenCalledWith("u1");
    expect(invalidateAfterMutation).toHaveBeenCalledWith(
      expect.anything(),
      "document.reindex",
    );
  });

  it("reports partial failure with the last error request id", async () => {
    listDocuments.mockImplementation(async (opts: { status: string }) =>
      opts.status === "uploaded"
        ? {
            items: [
              { document_id: "a", status: "uploaded" },
              { document_id: "b", status: "uploaded" },
            ],
            total: 2,
          }
        : { items: [], total: 0 },
    );
    reindexDocument
      .mockRejectedValueOnce(
        Object.assign(new Error("x"), { requestId: "req-1" }),
      )
      .mockResolvedValueOnce({});
    const { args, hook } = setup();
    await act(() => hook.result.current.handleReindexAllNonIndexedDocuments());
    expect(args.setActionFeedback).toHaveBeenLastCalledWith(
      'feedbackReindexQueuedWithFailed:{"queued":1,"failed":1}',
    );
    expect(args.setActionRequestId).toHaveBeenLastCalledWith("req-1");
    expect(args.setSelectedDocumentId).toHaveBeenCalledWith("b");
  });

  it("reports when nothing could be queued", async () => {
    listDocuments.mockImplementation(async (opts: { status: string }) =>
      opts.status === "failed"
        ? { items: [{ document_id: "a", status: "failed" }], total: 1 }
        : { items: [], total: 0 },
    );
    reindexDocument.mockRejectedValue(new Error("nope"));
    const { args, hook } = setup();
    await act(() => hook.result.current.handleReindexAllNonIndexedDocuments());
    expect(args.setActionFeedback).toHaveBeenLastCalledWith(
      "feedbackReindexNoneQueued",
    );
    expect(args.setActionRequestId).toHaveBeenLastCalledWith(null);
    expect(args.setSelectedDocumentId).not.toHaveBeenCalled();
  });

  it("surfaces a safe error when listing fails", async () => {
    listDocuments.mockRejectedValue(
      Object.assign(new Error("boom"), { requestId: "req-7" }),
    );
    const { args, hook } = setup();
    await act(() => hook.result.current.handleReindexAllNonIndexedDocuments());
    expect(args.setActionRequestId).toHaveBeenLastCalledWith("req-7");
    expect(args.setActionFeedback).toHaveBeenLastCalledWith(expect.any(String));
    expect(hook.result.current.isReindexAllPending).toBe(false);
  });

  it("ignores a second call while one is pending", async () => {
    let release: (v: unknown) => void = () => undefined;
    listDocuments.mockImplementation(
      () => new Promise((resolve) => (release = resolve)),
    );
    const { hook } = setup();
    let first: Promise<void> = Promise.resolve();
    act(() => {
      first = hook.result.current.handleReindexAllNonIndexedDocuments();
    });
    await waitFor(() =>
      expect(hook.result.current.isReindexAllPending).toBe(true),
    );
    await act(() => hook.result.current.handleReindexAllNonIndexedDocuments());
    expect(listDocuments).toHaveBeenCalledTimes(1);
    release({ items: [], total: 0 });
    listDocuments.mockResolvedValue({ items: [], total: 0 });
    await act(() => first);
  });
});

describe("useAssignCollections", () => {
  function setup(isUploadModalOpen = false) {
    const setActionFeedback = vi.fn();
    const setActionRequestId = vi.fn();
    const hook = renderHook(
      () =>
        useAssignCollections({
          tp,
          isUploadModalOpen,
          setActionFeedback,
          setActionRequestId,
        }),
      { wrapper: makeWrapper() },
    );
    return { hook, setActionFeedback, setActionRequestId };
  }

  it("does not fetch until a document is chosen", () => {
    const { hook } = setup();
    expect(getDocumentCollections).not.toHaveBeenCalled();
    expect(hook.result.current.assignDocumentId).toBeNull();
    expect(listCollections).not.toHaveBeenCalled();
  });

  it("loads upload collections when the modal is open", async () => {
    listCollections.mockResolvedValue({ items: [], total: 0 });
    setup(true);
    await waitFor(() => expect(listCollections).toHaveBeenCalled());
  });

  it("loads membership for the selected document and saves it", async () => {
    getDocumentCollections.mockResolvedValue({ items: [] });
    listCollections.mockResolvedValue({ items: [], total: 0 });
    setDocumentCollections.mockResolvedValue({});
    const { hook, setActionFeedback, setActionRequestId } = setup();
    act(() => {
      hook.result.current.setAssignDocumentId("doc-1");
      hook.result.current.setAssignDocumentName("Doc");
    });
    await waitFor(() =>
      expect(getDocumentCollections).toHaveBeenCalledWith("doc-1"),
    );
    await act(async () => {
      await hook.result.current.assignCollectionsMutation.mutateAsync(["c1"]);
    });
    expect(setDocumentCollections).toHaveBeenCalledWith("doc-1", ["c1"]);
    expect(setActionFeedback).toHaveBeenCalledWith("feedbackCollectionSaved");
    expect(setActionRequestId).toHaveBeenCalledWith(null);
    expect(invalidateAfterMutation).toHaveBeenCalledWith(
      expect.anything(),
      "collection.document.add",
    );
    expect(hook.result.current.assignDocumentId).toBeNull();
    expect(hook.result.current.assignDocumentName).toBe("");
  });

  it("falls back to an empty document id when none is selected", async () => {
    getDocumentCollections.mockResolvedValue({ items: [] });
    setDocumentCollections.mockResolvedValue({});
    const { hook } = setup();
    await act(async () => {
      await hook.result.current.docCollectionsQuery.refetch();
      await hook.result.current.assignCollectionsMutation.mutateAsync([]);
    });
    expect(getDocumentCollections).toHaveBeenCalledWith("");
    expect(setDocumentCollections).toHaveBeenCalledWith("", []);
  });

  it("exposes a save error when the mutation fails", async () => {
    getDocumentCollections.mockResolvedValue({ items: [] });
    listCollections.mockResolvedValue({ items: [], total: 0 });
    setDocumentCollections.mockRejectedValue(new Error("denied"));
    const { hook } = setup();
    act(() => hook.result.current.setAssignDocumentId("doc-1"));
    await act(async () => {
      await hook.result.current.assignCollectionsMutation
        .mutateAsync(["c1"])
        .catch(() => undefined);
    });
    await waitFor(() =>
      expect(hook.result.current.assignSaveError).toEqual(expect.any(String)),
    );
    expect(hook.result.current.assignSaveError).not.toBe("");
    expect(hook.result.current.assignDocumentId).toBe("doc-1");
  });
});

describe("useIndexingStatusSummary", () => {
  it("combines per-status totals", async () => {
    listDocuments.mockImplementation(async (opts: { status?: string }) => ({
      items: [],
      total: {
        undefined: 10,
        uploaded: 1,
        indexed: 6,
        processing: 0,
        failed: 3,
      }[String(opts.status)],
    }));
    const { result } = renderHook(() => useIndexingStatusSummary(), {
      wrapper: makeWrapper(),
    });
    await waitFor(() => expect(result.current.data).toBeDefined());
    expect(result.current.data).toEqual({
      total: 10,
      uploaded: 1,
      indexed: 6,
      processing: 0,
      failed: 3,
    });
  });

  it("defaults a missing processing total to zero", async () => {
    listDocuments.mockResolvedValue({ items: [], total: 4 });
    listDocuments.mockImplementation(async (opts: { status?: string }) =>
      opts.status === "processing" ? { items: [] } : { items: [], total: 4 },
    );
    const { result } = renderHook(() => useIndexingStatusSummary(), {
      wrapper: makeWrapper(),
    });
    await waitFor(() => expect(result.current.data).toBeDefined());
    expect(result.current.data?.processing).toBe(0);
    expect(result.current.data?.total).toBe(4);
  });

  it("defaults missing totals to zero and polls while processing", async () => {
    listDocuments.mockImplementation(async (opts: { status?: string }) =>
      opts.status === "processing" ? { items: [], total: 2 } : { items: [] },
    );
    const { result } = renderHook(() => useIndexingStatusSummary(), {
      wrapper: makeWrapper(),
    });
    await waitFor(() => expect(result.current.data).toBeDefined());
    expect(result.current.data).toEqual({
      total: 0,
      uploaded: 0,
      indexed: 0,
      processing: 2,
      failed: 0,
    });
  });
});

describe("useDocumentsList", () => {
  it("uses keyset pages for the default sort", async () => {
    listDocuments.mockResolvedValue({
      items: [{ document_id: "a", status: "indexed" }],
      total: 1,
      next_cursor: null,
    });
    const { result } = renderHook(
      () => useDocumentsList({ limit: 20, offset: 0 }),
      { wrapper: makeWrapper() },
    );
    await waitFor(() => expect(result.current.documents).toHaveLength(1));
    expect(result.current.cursorMode).toBe(true);
    expect(result.current.total).toBe(1);
    expect(result.current.hasMore).toBe(false);
    expect(listDocuments).toHaveBeenCalledWith(
      expect.objectContaining({ include_total: true }),
    );
    expect(listDocuments.mock.calls[0][0]).not.toHaveProperty("offset");
  });

  it("loads the next keyset page with the cursor and no total", async () => {
    listDocuments
      .mockResolvedValueOnce({
        items: [{ document_id: "a", status: "indexed" }],
        total: 2,
        next_cursor: "cur-2",
      })
      .mockResolvedValueOnce({
        items: [{ document_id: "b", status: "indexed" }],
        next_cursor: null,
      });
    const { result } = renderHook(() => useDocumentsList({ limit: 1 }), {
      wrapper: makeWrapper(),
    });
    await waitFor(() => expect(result.current.hasMore).toBe(true));
    act(() => result.current.loadMore());
    await waitFor(() => expect(result.current.documents).toHaveLength(2));
    expect(listDocuments).toHaveBeenLastCalledWith(
      expect.objectContaining({ cursor: "cur-2", include_total: undefined }),
    );
    expect(result.current.hasMore).toBe(false);
  });

  it("uses offset pages for other sorts", async () => {
    listDocuments.mockResolvedValue({
      items: [{ document_id: "a", status: "processing" }],
      total: 5,
    });
    const { result } = renderHook(
      () => useDocumentsList({ limit: 20, offset: 20, sort_by: "filename" }),
      { wrapper: makeWrapper() },
    );
    await waitFor(() => expect(result.current.documents).toHaveLength(1));
    expect(result.current.cursorMode).toBe(false);
    expect(result.current.total).toBe(5);
    expect(result.current.hasMore).toBe(false);
    expect(result.current.isLoadingMore).toBe(false);
    expect(result.current.loadMore()).toBeUndefined();
    expect(listDocuments).toHaveBeenCalledWith(
      expect.objectContaining({ offset: 20, sort_by: "filename" }),
    );
  });

  it("returns an empty list and null total before data arrives", () => {
    listDocuments.mockReturnValue(new Promise(() => undefined));
    const { result } = renderHook(
      () => useDocumentsList({ sort_by: "status" }),
      { wrapper: makeWrapper() },
    );
    expect(result.current.documents).toEqual([]);
    expect(result.current.total).toBeNull();
  });
});
