import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { DragEvent, ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const uploadDocument = vi.fn();
const deleteDocument = vi.fn();
const bulkDeleteDocuments = vi.fn();
const downloadDocumentFile = vi.fn();
const reindexDocument = vi.fn();
const invalidateAfterMutation = vi.fn();
const triggerBlobDownload = vi.fn();

vi.mock("@/lib/api/documents", () => ({
  uploadDocument: (...a: unknown[]) => uploadDocument(...a),
  deleteDocument: (...a: unknown[]) => deleteDocument(...a),
  bulkDeleteDocuments: (...a: unknown[]) => bulkDeleteDocuments(...a),
  downloadDocumentFile: (...a: unknown[]) => downloadDocumentFile(...a),
  reindexDocument: (...a: unknown[]) => reindexDocument(...a),
}));
vi.mock("@/lib/api/query", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/query")>();
  return {
    ...actual,
    invalidateAfterMutation: (...a: unknown[]) => invalidateAfterMutation(...a),
  };
});
vi.mock("@/lib/analytics", () => ({ trackActivationEvent: vi.fn() }));
vi.mock("@/components/documents/list/documents-list-format", () => ({
  triggerBlobDownload: (...a: unknown[]) => triggerBlobDownload(...a),
}));

import { useDocumentRowMutations } from "./useDocumentRowMutations";
import { useDocumentUploads } from "./useDocumentUploads";

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const tp = ((key: string, values?: Record<string, unknown>) =>
  values ? `${key}:${JSON.stringify(values)}` : key) as never;

const pdf = (name = "a.pdf") =>
  new File(["x"], name, { type: "application/pdf" });

function dragEvent(files: File[] = [], insideTarget = false) {
  return {
    currentTarget: { contains: () => insideTarget },
    relatedTarget: null,
    preventDefault: vi.fn(),
    stopPropagation: vi.fn(),
    dataTransfer: { files },
  } as unknown as DragEvent<HTMLElement>;
}

beforeEach(() => {
  for (const m of [
    uploadDocument,
    deleteDocument,
    bulkDeleteDocuments,
    downloadDocumentFile,
    reindexDocument,
    invalidateAfterMutation,
    triggerBlobDownload,
  ]) {
    m.mockReset();
  }
});

describe("useDocumentRowMutations", () => {
  function setup(selectedDocumentId: string | null = "d1") {
    const args = {
      tp,
      selectedDocumentId,
      setSelectedDocumentId: vi.fn(),
      setSelectedIds: vi.fn(),
      setActionFeedback: vi.fn(),
      setActionRequestId: vi.fn(),
    };
    const hook = renderHook(() => useDocumentRowMutations(args), { wrapper });
    return { args, hook };
  }

  it("clears the selection when the selected document is deleted", async () => {
    deleteDocument.mockResolvedValue({ status: "deleted" });
    const { args, hook } = setup();
    await act(() => hook.result.current.deleteMutation.mutateAsync("d1"));
    expect(args.setActionFeedback).toHaveBeenCalledWith(
      'deleteRequested:{"status":"deleted"}',
    );
    expect(args.setSelectedDocumentId).toHaveBeenCalledWith(null);
    expect(invalidateAfterMutation).toHaveBeenCalledWith(
      expect.anything(),
      "document.delete",
    );
  });

  it("keeps the selection when another document is deleted", async () => {
    deleteDocument.mockResolvedValue({ status: "deleting" });
    const { args, hook } = setup();
    await act(() => hook.result.current.deleteMutation.mutateAsync("other"));
    expect(args.setSelectedDocumentId).not.toHaveBeenCalled();
  });

  it("explains policy retention with the hold reason", async () => {
    deleteDocument.mockResolvedValue({
      status: "retained_by_policy",
      hold_reason: "legal hold",
    });
    const { args, hook } = setup();
    await act(() => hook.result.current.deleteMutation.mutateAsync("d1"));
    expect(args.setActionFeedback).toHaveBeenCalledWith(
      'deleteRetained:{"reason":"legal hold"}',
    );
    expect(args.setSelectedDocumentId).not.toHaveBeenCalled();
  });

  it("falls back to a generic retention reason", async () => {
    deleteDocument.mockResolvedValue({ status: "retained_by_policy" });
    const { args, hook } = setup();
    await act(() => hook.result.current.deleteMutation.mutateAsync("d1"));
    expect(args.setActionFeedback).toHaveBeenCalledWith(
      'deleteRetained:{"reason":"noReason"}',
    );
  });

  it("reports a delete failure with its request id", async () => {
    deleteDocument.mockRejectedValue(
      Object.assign(new Error("x"), { requestId: "req-d" }),
    );
    const { args, hook } = setup();
    await act(async () => {
      await hook.result.current.deleteMutation
        .mutateAsync("d1")
        .catch(() => undefined);
    });
    expect(args.setActionRequestId).toHaveBeenLastCalledWith("req-d");
    expect(args.setActionFeedback).toHaveBeenLastCalledWith(expect.any(String));
  });

  it("summarises a bulk delete and clears the selection", async () => {
    bulkDeleteDocuments.mockResolvedValue({
      accepted: 2,
      retained: 1,
      errors: 3,
    });
    const { args, hook } = setup();
    await act(() =>
      hook.result.current.bulkDeleteMutation.mutateAsync(["a", "b"]),
    );
    expect(args.setActionFeedback).toHaveBeenCalledWith(
      'bulkDeleteQueued:{"count":2}, bulkDeleteRetained:{"count":1}, bulkDeleteErrors:{"count":3}.',
    );
    expect(args.setSelectedIds).toHaveBeenCalledWith(new Set());
    expect(bulkDeleteDocuments).toHaveBeenCalledWith(["a", "b"]);
  });

  it("omits zero counts in a bulk delete summary", async () => {
    bulkDeleteDocuments.mockResolvedValue({
      accepted: 0,
      retained: 0,
      errors: 0,
    });
    const { args, hook } = setup();
    await act(() => hook.result.current.bulkDeleteMutation.mutateAsync(["a"]));
    expect(args.setActionFeedback).toHaveBeenCalledWith(".");
  });

  it("reports a bulk delete failure", async () => {
    bulkDeleteDocuments.mockRejectedValue(
      Object.assign(new Error("bulk failed"), { requestId: "req-b" }),
    );
    const { args, hook } = setup();
    await act(async () => {
      await hook.result.current.bulkDeleteMutation
        .mutateAsync(["a"])
        .catch(() => undefined);
    });
    expect(args.setActionRequestId).toHaveBeenLastCalledWith("req-b");
    expect(args.setSelectedIds).not.toHaveBeenCalled();
  });

  it("queues a reindex and selects the document", async () => {
    reindexDocument.mockResolvedValue({ queue_status: "queued" });
    const { args, hook } = setup();
    await act(() => hook.result.current.reindexMutation.mutateAsync("d9"));
    expect(args.setActionFeedback).toHaveBeenCalledWith(
      'reindexRequested:{"documentId":"d9","status":"queued"}',
    );
    expect(args.setSelectedDocumentId).toHaveBeenCalledWith("d9");
    expect(invalidateAfterMutation).toHaveBeenCalledWith(
      expect.anything(),
      "document.reindex",
    );
  });

  it("reports a reindex failure", async () => {
    reindexDocument.mockRejectedValue(
      Object.assign(new Error("x"), { requestId: "req-r" }),
    );
    const { args, hook } = setup();
    await act(async () => {
      await hook.result.current.reindexMutation
        .mutateAsync("d9")
        .catch(() => undefined);
    });
    expect(args.setActionRequestId).toHaveBeenLastCalledWith("req-r");
    expect(args.setSelectedDocumentId).not.toHaveBeenCalled();
  });

  it("downloads a file and clears feedback", async () => {
    const blob = new Blob(["data"]);
    downloadDocumentFile.mockResolvedValue(blob);
    const { args, hook } = setup();
    await act(() =>
      hook.result.current.downloadMutation.mutateAsync({
        documentId: "d1",
        filename: "report.pdf",
      }),
    );
    expect(downloadDocumentFile).toHaveBeenCalledWith("d1");
    expect(triggerBlobDownload).toHaveBeenCalledWith(blob, "report.pdf");
    expect(args.setActionFeedback).toHaveBeenCalledWith(null);
  });

  it("reports a download failure without triggering a save", async () => {
    downloadDocumentFile.mockRejectedValue(
      Object.assign(new Error("gone"), { requestId: "req-x" }),
    );
    const { args, hook } = setup();
    await act(async () => {
      await hook.result.current.downloadMutation
        .mutateAsync({ documentId: "d1", filename: "r.pdf" })
        .catch(() => undefined);
    });
    expect(triggerBlobDownload).not.toHaveBeenCalled();
    expect(args.setActionRequestId).toHaveBeenLastCalledWith("req-x");
  });
});

describe("useDocumentUploads", () => {
  function setup(canUpload = true) {
    const args = {
      tp,
      capabilities: { canUpload },
      setSelectedDocumentId: vi.fn(),
      setChunksOffset: vi.fn(),
      setActionFeedback: vi.fn(),
      setActionRequestId: vi.fn(),
    };
    const hook = renderHook(() => useDocumentUploads(args), { wrapper });
    return { args, hook };
  }

  const ok = {
    document_id: "d1",
    filename: "a.pdf",
    message: "ok",
    duplicate_detected: false,
  };

  /** An upload that stays pending until its signal aborts. */
  function pendingUpload() {
    uploadDocument.mockImplementation(
      (_f: File, _m: unknown, signal: AbortSignal) =>
        new Promise((_resolve, reject) => {
          signal.addEventListener("abort", () =>
            reject(new DOMException("aborted", "AbortError")),
          );
        }),
    );
  }

  it("uploads files and exposes queue state", async () => {
    uploadDocument.mockResolvedValue(ok);
    const { args, hook } = setup();
    await act(() => hook.result.current.handleFileUpload([pdf()]));
    expect(hook.result.current.isUploading).toBe(false);
    expect(hook.result.current.uploadFeedback?.state).toBe("success");
    expect(hook.result.current.uploadHistory).toHaveLength(1);
    expect(args.setSelectedDocumentId).toHaveBeenCalledWith("d1");
  });

  it("toggles the modal and closes it when idle", () => {
    const { hook } = setup();
    act(() => hook.result.current.setIsUploadModalOpen(true));
    expect(hook.result.current.isUploadModalOpen).toBe(true);
    act(() => hook.result.current.handleUploadModalClose());
    expect(hook.result.current.isUploadModalOpen).toBe(false);
    expect(hook.result.current.uploadFeedback).toBeNull();
  });

  it("cancels everything when the modal closes mid-upload", async () => {
    pendingUpload();
    const { hook } = setup();
    let batch: Promise<void> = Promise.resolve();
    act(() => {
      batch = hook.result.current.handleFileUpload([
        pdf("a.pdf"),
        pdf("b.pdf"),
      ]);
    });
    await waitFor(() => expect(hook.result.current.isUploading).toBe(true));
    act(() => hook.result.current.handleUploadModalClose());
    await act(() => batch);
    expect(hook.result.current.isUploadModalOpen).toBe(false);
    expect(
      hook.result.current.uploadProgress?.items.map((i) => i.state),
    ).toEqual(["canceled", "canceled"]);
    expect(hook.result.current.isUploading).toBe(false);
    expect(uploadDocument).toHaveBeenCalledTimes(1);
  });

  it("keeps finished items when the whole queue is canceled", async () => {
    uploadDocument.mockResolvedValueOnce(ok).mockImplementationOnce(
      (_f: File, _m: unknown, signal: AbortSignal) =>
        new Promise((_resolve, reject) => {
          signal.addEventListener("abort", () =>
            reject(new DOMException("aborted", "AbortError")),
          );
        }),
    );
    const { hook } = setup();
    let batch: Promise<void> = Promise.resolve();
    act(() => {
      batch = hook.result.current.handleFileUpload([
        pdf("a.pdf"),
        pdf("b.pdf"),
      ]);
    });
    await waitFor(() => expect(uploadDocument).toHaveBeenCalledTimes(2));
    act(() => hook.result.current.cancelAllUploads());
    await act(() => batch);
    expect(
      hook.result.current.uploadProgress?.items.map((i) => i.state),
    ).toEqual(["queued", "canceled"]);
  });

  it("cancels a single upload by index", async () => {
    pendingUpload();
    const { hook } = setup();
    let batch: Promise<void> = Promise.resolve();
    act(() => {
      batch = hook.result.current.handleFileUpload([pdf()]);
    });
    await waitFor(() => expect(hook.result.current.isUploading).toBe(true));
    act(() => hook.result.current.cancelUploadAtIndex(0));
    expect(hook.result.current.uploadFeedback).toEqual({
      state: "canceled",
      message: "feedbackUploadCanceled",
    });
    await act(() => batch);
    expect(hook.result.current.uploadProgress?.items[0].state).toBe("canceled");
  });

  it("ignores cancel for an unknown index and with no progress", () => {
    const { hook } = setup();
    act(() => hook.result.current.cancelUploadAtIndex(3));
    expect(hook.result.current.uploadProgress).toBeNull();
    act(() => hook.result.current.cancelAllUploads());
    expect(hook.result.current.uploadProgress).toBeNull();
    expect(hook.result.current.uploadFeedback?.message).toBe(
      "feedbackUploadQueueCanceled",
    );
  });

  it("ignores cancel for an index outside the batch", async () => {
    uploadDocument.mockResolvedValue(ok);
    const { hook } = setup();
    await act(() => hook.result.current.handleFileUpload([pdf()]));
    act(() => hook.result.current.cancelUploadAtIndex(5));
    expect(hook.result.current.uploadProgress?.items[0].state).toBe("queued");
  });

  it("retries a failed item with the original metadata", async () => {
    uploadDocument
      .mockRejectedValueOnce(new Error("temporary"))
      .mockResolvedValueOnce(ok);
    const { hook } = setup();
    const metadata = { collection_ids: ["c1"] } as never;
    await act(() => hook.result.current.handleFileUpload([pdf()], metadata));
    expect(hook.result.current.uploadProgress?.items[0].state).toBe("failed");
    act(() => hook.result.current.handleRetryItem(0));
    await waitFor(() => expect(uploadDocument).toHaveBeenCalledTimes(2));
    expect(uploadDocument.mock.calls[1][1]).toEqual(metadata);
    await waitFor(() =>
      expect(hook.result.current.uploadFeedback?.state).toBe("success"),
    );
  });

  it("retries only the chosen item in a multi-file batch", async () => {
    uploadDocument
      .mockResolvedValueOnce(ok)
      .mockRejectedValueOnce(new Error("temporary"))
      .mockResolvedValueOnce(ok);
    const { hook } = setup();
    await act(() =>
      hook.result.current.handleFileUpload([pdf("a.pdf"), pdf("b.pdf")]),
    );
    act(() => hook.result.current.handleRetryItem(1));
    await waitFor(() => expect(uploadDocument).toHaveBeenCalledTimes(3));
    expect(uploadDocument.mock.calls[2][0].name).toBe("b.pdf");
  });

  it("does not retry an index with no stored file", () => {
    const { hook } = setup();
    act(() => hook.result.current.handleRetryItem(0));
    expect(uploadDocument).not.toHaveBeenCalled();
  });

  it("does not retry while another upload is running", async () => {
    pendingUpload();
    const { hook } = setup();
    let batch: Promise<void> = Promise.resolve();
    act(() => {
      batch = hook.result.current.handleFileUpload([pdf()]);
    });
    await waitFor(() => expect(hook.result.current.isUploading).toBe(true));
    act(() => hook.result.current.handleRetryItem(0));
    expect(uploadDocument).toHaveBeenCalledTimes(1);
    act(() => hook.result.current.cancelAllUploads());
    await act(() => batch);
  });

  it("tracks page drag state when uploads are allowed", () => {
    const { hook } = setup();
    const over = dragEvent();
    act(() => hook.result.current.handlePageUploadDragOver(over));
    expect(over.preventDefault).toHaveBeenCalled();
    expect(over.stopPropagation).toHaveBeenCalled();
    expect(hook.result.current.isPageDropActive).toBe(true);
    // moving over a child keeps the drop zone active
    act(() =>
      hook.result.current.handlePageUploadDragLeave(dragEvent([], true)),
    );
    expect(hook.result.current.isPageDropActive).toBe(true);
    act(() => hook.result.current.handlePageUploadDragLeave(dragEvent()));
    expect(hook.result.current.isPageDropActive).toBe(false);
  });

  it("does not activate the drop zone without upload permission", () => {
    const { hook } = setup(false);
    act(() => hook.result.current.handlePageUploadDragOver(dragEvent()));
    expect(hook.result.current.isPageDropActive).toBe(false);
  });

  it("uploads dropped files and opens the modal", async () => {
    uploadDocument.mockResolvedValue(ok);
    const { hook } = setup();
    await act(() =>
      hook.result.current.handlePageUploadDrop(dragEvent([pdf()])),
    );
    expect(hook.result.current.isUploadModalOpen).toBe(true);
    expect(uploadDocument).toHaveBeenCalledTimes(1);
  });

  it("ignores drops without permission or without files", async () => {
    const denied = setup(false);
    await act(() =>
      denied.hook.result.current.handlePageUploadDrop(dragEvent([pdf()])),
    );
    expect(uploadDocument).not.toHaveBeenCalled();
    const empty = setup(true);
    await act(() =>
      empty.hook.result.current.handlePageUploadDrop(dragEvent([])),
    );
    expect(empty.hook.result.current.isUploadModalOpen).toBe(false);
    expect(uploadDocument).not.toHaveBeenCalled();
  });

  it("treats a missing file list as no files", async () => {
    const { hook } = setup();
    const event = {
      ...dragEvent(),
      dataTransfer: {},
    } as unknown as DragEvent<HTMLElement>;
    await act(() => hook.result.current.handlePageUploadDrop(event));
    expect(uploadDocument).not.toHaveBeenCalled();
  });
});
