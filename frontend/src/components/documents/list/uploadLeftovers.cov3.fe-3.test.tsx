import { QueryClient } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { UploadCollectionSelect } from "@/components/documents/list/UploadCollectionSelect";
import {
  runUploadBatch,
  type UploadBatchContext,
} from "@/components/documents/list/upload-batch";
import type { CollectionListItemResponse } from "@/lib/api/collections";

const uploadDocument = vi.fn();

vi.mock("@/lib/api/documents", () => ({
  uploadDocument: (...args: unknown[]) => uploadDocument(...args),
}));
vi.mock("@/lib/api/query", () => ({
  invalidateAfterMutation: vi.fn(),
}));
vi.mock("@/lib/analytics", () => ({
  trackActivationEvent: vi.fn(),
}));

beforeEach(() => {
  uploadDocument.mockReset();
});

describe("runUploadBatch after the progress was cleared", () => {
  it("does not resurrect progress when the batch finishes", async () => {
    uploadDocument.mockResolvedValue({
      document_id: "d1",
      filename: "a.pdf",
      message: "ok",
      duplicate_detected: false,
    });
    const updaterResults: unknown[] = [];
    const ctx = {
      tp: (key: string) => key,
      queryClient: new QueryClient(),
      uploadControllersRef: { current: new Map<number, AbortController>() },
      canceledUploadIndexesRef: { current: new Set<number>() },
      cancelAllUploadsRequestedRef: { current: false },
      currentBatchFilesRef: { current: [] as File[] },
      currentBatchMetadataRef: { current: {} },
      setActionFeedback: vi.fn(),
      setActionRequestId: vi.fn(),
      setIsUploading: vi.fn(),
      // the progress state was reset by someone else: updaters receive null
      setUploadProgress: (value: unknown) => {
        if (typeof value === "function") {
          updaterResults.push((value as (p: null) => unknown)(null));
        }
      },
      setUploadFeedback: vi.fn(),
      setUploadHistory: vi.fn(),
      setSelectedDocumentId: vi.fn(),
      setChunksOffset: vi.fn(),
    };

    await runUploadBatch(ctx as unknown as UploadBatchContext, [
      new File(["x"], "a.pdf", { type: "application/pdf" }),
    ]);

    expect(updaterResults).toEqual([null]);
    expect(ctx.setSelectedDocumentId).toHaveBeenCalledWith("d1");
  });
});

describe("UploadCollectionSelect clearing", () => {
  it("reports an empty id when the selection returns to none", () => {
    const onChange = vi.fn();
    render(
      <UploadCollectionSelect
        collections={
          [
            { collection_id: "c1", name: "Finance" },
          ] as CollectionListItemResponse[]
        }
        value="c1"
        onChange={onChange}
        disabled={false}
      />,
    );

    fireEvent.change(screen.getByRole("combobox"), { target: { value: "" } });

    expect(onChange).toHaveBeenCalledWith("");
    expect(screen.getByRole("option", { name: "Finance" })).toBeInTheDocument();
  });
});
