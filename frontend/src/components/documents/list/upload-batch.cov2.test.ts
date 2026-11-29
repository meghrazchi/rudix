import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

const uploadDocument = vi.fn();
const invalidateAfterMutation = vi.fn();
const trackActivationEvent = vi.fn();

vi.mock("@/lib/api/documents", () => ({
  uploadDocument: (...args: unknown[]) => uploadDocument(...args),
}));
vi.mock("@/lib/api/query", () => ({
  invalidateAfterMutation: (...args: unknown[]) =>
    invalidateAfterMutation(...args),
}));
vi.mock("@/lib/analytics", () => ({
  trackActivationEvent: (...args: unknown[]) => trackActivationEvent(...args),
}));

import {
  hasCancelableUploads,
  runUploadBatch,
  updateUploadProgressItem,
  type UploadBatchContext,
} from "./upload-batch";

type Item = { state: string; canRetry: boolean; message: string | null };
type Feedback = { state: string; message: string; requestId?: string | null };

function tp(key: string, values?: Record<string, unknown>) {
  return values ? `${key}:${JSON.stringify(values)}` : key;
}

function makeCtx() {
  const state: {
    feedback: Feedback[];
    progress: { items: Item[] } | null;
    history: unknown[];
    isUploading: boolean[];
    selected: unknown[];
    chunks: unknown[];
  } = {
    feedback: [],
    progress: null,
    history: [],
    isUploading: [],
    selected: [],
    chunks: [],
  };
  const ctx = {
    tp: tp as never,
    queryClient: new QueryClient(),
    uploadControllersRef: { current: new Map<number, AbortController>() },
    canceledUploadIndexesRef: { current: new Set<number>() },
    cancelAllUploadsRequestedRef: { current: false },
    currentBatchFilesRef: { current: [] as File[] },
    currentBatchMetadataRef: { current: {} },
    setActionFeedback: vi.fn(),
    setActionRequestId: vi.fn(),
    setIsUploading: (v: boolean) => state.isUploading.push(v),
    setUploadProgress: (v: unknown) => {
      state.progress =
        typeof v === "function"
          ? (v as (p: unknown) => never)(state.progress)
          : (v as never);
    },
    setUploadFeedback: (v: Feedback) => state.feedback.push(v),
    setUploadHistory: (fn: (prev: unknown[]) => unknown[]) => {
      state.history = fn(state.history);
    },
    setSelectedDocumentId: (v: unknown) => state.selected.push(v),
    setChunksOffset: (v: unknown) => state.chunks.push(v),
  } as unknown as UploadBatchContext;
  return { ctx, state };
}

const pdf = (name = "a.pdf") =>
  new File(["x"], name, { type: "application/pdf" });

const okResult = (extra: Record<string, unknown> = {}) => ({
  document_id: "d1",
  filename: "a.pdf",
  message: "ok",
  duplicate_detected: false,
  ...extra,
});

beforeEach(() => {
  uploadDocument.mockReset();
  invalidateAfterMutation.mockReset();
  trackActivationEvent.mockReset();
});

describe("updateUploadProgressItem / hasCancelableUploads", () => {
  const items = [
    {
      fileName: "a",
      state: "pending" as const,
      message: "m",
      requestId: "r",
      canRetry: false,
    },
    {
      fileName: "b",
      state: "queued" as const,
      message: null,
      requestId: null,
      canRetry: false,
    },
  ];

  it("updates only the targeted item and keeps old message and id", () => {
    const out = updateUploadProgressItem(items, 0, "uploading");
    expect(out[0]).toMatchObject({
      state: "uploading",
      message: "m",
      requestId: "r",
    });
    expect(out[1]).toBe(items[1]);
    const out2 = updateUploadProgressItem(items, 0, "failed", "x", "req");
    expect(out2[0]).toMatchObject({ message: "x", requestId: "req" });
  });

  it("detects cancelable uploads", () => {
    expect(hasCancelableUploads(null)).toBe(false);
    expect(hasCancelableUploads({ items } as never)).toBe(true);
    expect(hasCancelableUploads({ items: [items[1]] } as never)).toBe(false);
    expect(
      hasCancelableUploads({ items: [{ state: "uploading" }] } as never),
    ).toBe(true);
  });
});

describe("runUploadBatch", () => {
  it("returns early for an empty batch", async () => {
    const { ctx, state } = makeCtx();
    await runUploadBatch(ctx, []);
    expect(state.isUploading).toEqual([]);
    expect(uploadDocument).not.toHaveBeenCalled();
  });

  it("uploads successfully and tracks activation", async () => {
    uploadDocument.mockResolvedValue(okResult());
    const { ctx, state } = makeCtx();
    await runUploadBatch(ctx, [pdf()], { collection_ids: ["c"] } as never);
    expect(uploadDocument).toHaveBeenCalledWith(
      expect.any(File),
      { collection_ids: ["c"] },
      expect.any(AbortSignal),
    );
    expect(trackActivationEvent).toHaveBeenCalledWith(
      "activation.first_upload",
      expect.objectContaining({ count: 1 }),
    );
    expect(invalidateAfterMutation).toHaveBeenCalledWith(
      ctx.queryClient,
      "document.upload",
    );
    expect(state.selected).toEqual(["d1"]);
    expect(state.chunks).toEqual([0]);
    expect(state.isUploading).toEqual([true, false]);
    expect(state.history[0]).toMatchObject({
      total: 1,
      succeeded: 1,
      failed: 0,
    });
    expect(state.feedback.at(-1)?.state).toBe("success");
    expect(state.progress?.items[0].state).toBe("queued");
  });

  it("advances the current file name between successful uploads", async () => {
    uploadDocument.mockResolvedValue(okResult());
    const { ctx, state } = makeCtx();
    await runUploadBatch(ctx, [pdf("a.pdf"), pdf("b.pdf")]);
    expect(state.progress!.items.map((i) => i.state)).toEqual([
      "queued",
      "queued",
    ]);
    expect(state.history[0]).toMatchObject({ total: 2, succeeded: 2 });
    expect(state.feedback.at(-1)?.state).toBe("success");
  });

  it("marks duplicates as queued_duplicate", async () => {
    uploadDocument.mockResolvedValue(okResult({ duplicate_detected: true }));
    const { ctx, state } = makeCtx();
    await runUploadBatch(ctx, [pdf()]);
    expect(state.progress?.items[0].state).toBe("queued_duplicate");
  });

  it("fails validation without calling the API", async () => {
    const { ctx, state } = makeCtx();
    await runUploadBatch(ctx, [new File(["x"], "bad.exe")]);
    expect(uploadDocument).not.toHaveBeenCalled();
    expect(state.feedback.at(-1)?.state).toBe("failed");
    expect(state.feedback.at(-1)?.message).toMatch(/Unsupported file type/);
    expect(trackActivationEvent).not.toHaveBeenCalled();
  });

  it("uses the generic all-failed message for several failures", async () => {
    const { ctx, state } = makeCtx();
    await runUploadBatch(ctx, [
      new File(["x"], "a.exe"),
      new File(["x"], "b.exe"),
    ]);
    expect(state.feedback.at(-1)?.message).toContain("uploadAllFailed");
  });

  it("records an API failure and keeps uploading the rest", async () => {
    uploadDocument
      .mockRejectedValueOnce(new Error("server said no"))
      .mockResolvedValueOnce(okResult({ document_id: "d2" }));
    const { ctx, state } = makeCtx();
    await runUploadBatch(ctx, [pdf("a.pdf"), pdf("b.pdf")]);
    const items = state.progress!.items;
    expect(items[0].state).toBe("failed");
    expect(items[0].canRetry).toBe(true);
    expect(items[1].state).toBe("queued");
    expect(state.feedback.at(-1)?.state).toBe("queued");
    expect(state.feedback.at(-1)?.message).toContain("uploadFailedCount");
    expect(state.history[0]).toMatchObject({ succeeded: 1, failed: 1 });
  });

  it("treats abort errors as canceled", async () => {
    uploadDocument.mockRejectedValue(new DOMException("x", "AbortError"));
    const { ctx, state } = makeCtx();
    await runUploadBatch(ctx, [pdf()]);
    expect(state.progress?.items[0].state).toBe("canceled");
    expect(state.feedback.at(-1)?.state).toBe("canceled");
    expect(invalidateAfterMutation).not.toHaveBeenCalled();
  });

  it("continues after an aborted file that is not the last", async () => {
    uploadDocument
      .mockRejectedValueOnce(new DOMException("x", "AbortError"))
      .mockResolvedValueOnce(okResult());
    const { ctx, state } = makeCtx();
    await runUploadBatch(ctx, [pdf("a.pdf"), pdf("b.pdf")]);
    expect(state.progress!.items.map((i) => i.state)).toEqual([
      "canceled",
      "queued",
    ]);
  });

  it("treats an 'aborted' message error as canceled", async () => {
    uploadDocument.mockRejectedValue(new Error("Request aborted"));
    const { ctx, state } = makeCtx();
    await runUploadBatch(ctx, [pdf()]);
    expect(state.feedback.at(-1)?.state).toBe("canceled");
  });

  it("does not treat non-Error rejections as aborts", async () => {
    uploadDocument.mockRejectedValue("weird");
    const { ctx, state } = makeCtx();
    await runUploadBatch(ctx, [pdf()]);
    expect(state.feedback.at(-1)?.state).toBe("failed");
  });

  it("marks files canceled during upload as canceled", async () => {
    const { ctx, state } = makeCtx();
    uploadDocument.mockImplementationOnce(async () => {
      ctx.canceledUploadIndexesRef.current.add(0);
      ctx.canceledUploadIndexesRef.current.add(1);
      return okResult();
    });
    await runUploadBatch(ctx, [pdf("a.pdf"), pdf("b.pdf")]);
    expect(state.progress!.items.map((i) => i.state)).toEqual([
      "canceled",
      "canceled",
    ]);
    expect(uploadDocument).toHaveBeenCalledTimes(1);
    expect(state.feedback.at(-1)?.state).toBe("canceled");
  });

  it("discards the result of the last file canceled while uploading", async () => {
    const { ctx, state } = makeCtx();
    uploadDocument.mockImplementationOnce(async () => {
      ctx.canceledUploadIndexesRef.current.add(0);
      return okResult();
    });
    await runUploadBatch(ctx, [pdf("a.pdf")]);
    expect(state.progress!.items[0].state).toBe("canceled");
    expect(invalidateAfterMutation).not.toHaveBeenCalled();
  });

  it("cancels the remaining files when cancel-all is requested", async () => {
    const { ctx, state } = makeCtx();
    uploadDocument.mockImplementationOnce(async () => {
      ctx.cancelAllUploadsRequestedRef.current = true;
      return okResult();
    });
    await runUploadBatch(ctx, [pdf("a.pdf"), pdf("b.pdf")]);
    expect(state.progress!.items.map((i) => i.state)).toEqual([
      "queued",
      "canceled",
    ]);
    expect(state.feedback.at(-1)?.message).toContain("uploadCanceledCount");
    expect(ctx.cancelAllUploadsRequestedRef.current).toBe(false);
  });

  it("keeps only the ten most recent history records", async () => {
    uploadDocument.mockResolvedValue(okResult());
    const { ctx, state } = makeCtx();
    state.history = Array.from({ length: 10 }, (_, i) => ({ id: `old-${i}` }));
    await runUploadBatch(ctx, [pdf()]);
    expect(state.history).toHaveLength(10);
    expect((state.history[0] as { id: string }).id).toMatch(/^batch-/);
  });
});
