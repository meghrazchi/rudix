import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  configureDocumentOcr: vi.fn(),
  deleteDocument: vi.fn(),
  downloadDocumentFile: vi.fn(),
  overrideDocumentLanguage: vi.fn(),
  reindexDocument: vi.fn(),
  reindexDocumentGraph: vi.fn(),
  updateDocumentTrustStatus: vi.fn(),
  triggerBlobDownload: vi.fn(),
  invalidateAfterMutation: vi.fn(),
}));

vi.mock("@/lib/api/documents", () => ({
  configureDocumentOcr: api.configureDocumentOcr,
  deleteDocument: api.deleteDocument,
  downloadDocumentFile: api.downloadDocumentFile,
  overrideDocumentLanguage: api.overrideDocumentLanguage,
  reindexDocument: api.reindexDocument,
  reindexDocumentGraph: api.reindexDocumentGraph,
  updateDocumentTrustStatus: api.updateDocumentTrustStatus,
}));
vi.mock("@/components/documents/detail/detail-format", () => ({
  triggerBlobDownload: api.triggerBlobDownload,
}));
vi.mock("@/lib/api/query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/query")>()),
  invalidateAfterMutation: api.invalidateAfterMutation,
}));

import { normalizeApiError } from "@/lib/api/errors";
import {
  useDocumentDetailMutations,
  type QualityDrafts,
} from "@/components/documents/detail/useDocumentDetailMutations";
import { makeTd } from "@/components/documents/detail/tests/fake-ctl";

const drafts: QualityDrafts = {
  qualityStateDraft: "verified",
  qualityNotesDraft: "  notes  ",
  qualityOwnerDraft: " owner ",
  qualityReviewerDraft: " reviewer ",
  qualityDueDateDraft: "2026-02-01",
  qualityExpiryDateDraft: "",
  qualityReviewDateDraft: "2026-01-15",
  qualityTrustLevelDraft: " high ",
};

function setup(
  detail: Record<string, unknown> | null = { filename: " report.pdf " },
  draftOverrides: Partial<QualityDrafts> = {},
) {
  const handlers = {
    detailQuery: { refetch: vi.fn().mockResolvedValue(undefined) },
    statusQuery: { refetch: vi.fn().mockResolvedValue(undefined) },
    setActionFeedback: vi.fn(),
    setActionRequestId: vi.fn(),
    setLangOverrideOpen: vi.fn(),
    setOcrLangOverrideOpen: vi.fn(),
  };
  const queryClient = new QueryClient({
    defaultOptions: { mutations: { retry: false } },
  });
  const invalidate = vi.spyOn(queryClient, "invalidateQueries");
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  const view = renderHook(
    () =>
      useDocumentDetailMutations({
        documentId: "doc-1",
        td: makeTd() as never,
        detail: (detail ?? undefined) as never,
        qualityDrafts: { ...drafts, ...draftOverrides },
        ...handlers,
      }),
    { wrapper },
  );
  return { ...view, ...handlers, invalidate, queryClient };
}

const conflict = () =>
  normalizeApiError({
    status: 409,
    payload: { error: { message: "conflict" }, request_id: "req-409" },
  });

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  api.invalidateAfterMutation.mockResolvedValue(undefined);
});

describe("deleteMutation", () => {
  it("reports success and refreshes detail and status", async () => {
    api.deleteDocument.mockResolvedValue({ status: "deleting" });
    const ctx = setup();
    await act(() => ctx.result.current.deleteMutation.mutateAsync());
    expect(api.deleteDocument).toHaveBeenCalledWith("doc-1");
    expect(ctx.setActionFeedback).toHaveBeenCalledWith(
      'feedbackDeleteRequested{"status":"deleting"}',
    );
    expect(ctx.setActionRequestId).toHaveBeenCalledWith(null);
    expect(api.invalidateAfterMutation).toHaveBeenCalledWith(
      ctx.queryClient,
      "document.delete",
    );
    expect(ctx.detailQuery.refetch).toHaveBeenCalled();
    expect(ctx.statusQuery.refetch).toHaveBeenCalled();
  });

  it("maps a lifecycle conflict to a safe message with the request id", async () => {
    api.deleteDocument.mockRejectedValue(conflict());
    const ctx = setup();
    await act(async () => {
      await ctx.result.current.deleteMutation.mutateAsync().catch(() => null);
    });
    expect(ctx.setActionFeedback).toHaveBeenCalledWith(
      expect.stringContaining("cannot be deleted in its current lifecycle"),
    );
    expect(ctx.setActionRequestId).toHaveBeenCalledWith("req-409");
  });
});

describe("reindexMutation", () => {
  it("reindexes without input using no payload", async () => {
    api.reindexDocument.mockResolvedValue({ queue_status: "queued" });
    const ctx = setup();
    await act(() => ctx.result.current.reindexMutation.mutateAsync(undefined));
    expect(api.reindexDocument).toHaveBeenCalledWith("doc-1");
    expect(ctx.setActionFeedback).toHaveBeenCalledWith(
      'feedbackReindex{"queueStatus":"queued"}',
    );
    expect(api.invalidateAfterMutation).toHaveBeenCalledWith(
      ctx.queryClient,
      "document.reindex",
    );
  });

  it("sends a force payload and reports a forced reindex", async () => {
    api.reindexDocument.mockResolvedValue({ queue_status: "queued" });
    const ctx = setup();
    await act(() =>
      ctx.result.current.reindexMutation.mutateAsync({ force: true }),
    );
    expect(api.reindexDocument).toHaveBeenCalledWith("doc-1", { force: true });
    expect(ctx.setActionFeedback).toHaveBeenCalledWith(
      'feedbackForceReindex{"queueStatus":"queued"}',
    );
  });

  it("merges a profile payload and reports the profile label", async () => {
    api.reindexDocument.mockResolvedValue({ queue_status: "queued" });
    const ctx = setup();
    await act(() =>
      ctx.result.current.reindexMutation.mutateAsync({
        payload: { chunk_size: 200 } as never,
        label: "custom",
      }),
    );
    expect(api.reindexDocument).toHaveBeenCalledWith("doc-1", {
      chunk_size: 200,
    });
    expect(ctx.setActionFeedback).toHaveBeenCalledWith(
      'feedbackReindexWithProfile{"label":"custom","queueStatus":"queued"}',
    );
  });

  it("falls back to the plain call when the input carries no payload", async () => {
    api.reindexDocument.mockResolvedValue({ queue_status: "queued" });
    const ctx = setup();
    await act(() =>
      ctx.result.current.reindexMutation.mutateAsync({ label: "x" }),
    );
    expect(api.reindexDocument).toHaveBeenCalledWith("doc-1");
  });

  it("maps failures to a safe message", async () => {
    api.reindexDocument.mockRejectedValue(conflict());
    const ctx = setup();
    await act(async () => {
      await ctx.result.current.reindexMutation
        .mutateAsync(undefined)
        .catch(() => null);
    });
    expect(ctx.setActionFeedback).toHaveBeenCalledWith(
      expect.stringContaining("cannot be re-indexed"),
    );
    expect(ctx.setActionRequestId).toHaveBeenCalledWith("req-409");
  });
});

describe("graphReindexMutation", () => {
  it("queues a graph reindex and refreshes", async () => {
    api.reindexDocumentGraph.mockResolvedValue({ queue_status: "queued" });
    const ctx = setup();
    await act(() => ctx.result.current.graphReindexMutation.mutateAsync());
    expect(ctx.setActionFeedback).toHaveBeenCalledWith(
      'feedbackGraphReindex{"queueStatus":"queued"}',
    );
    expect(api.invalidateAfterMutation).toHaveBeenCalledWith(
      ctx.queryClient,
      "document.graph.reindex",
    );
    expect(ctx.statusQuery.refetch).toHaveBeenCalled();
  });

  it("maps failures", async () => {
    api.reindexDocumentGraph.mockRejectedValue(conflict());
    const ctx = setup();
    await act(async () => {
      await ctx.result.current.graphReindexMutation
        .mutateAsync()
        .catch(() => null);
    });
    expect(ctx.setActionRequestId).toHaveBeenCalledWith("req-409");
  });
});

describe("downloadMutation", () => {
  it("downloads using the trimmed filename and clears feedback", async () => {
    const blob = new Blob(["x"]);
    api.downloadDocumentFile.mockResolvedValue(blob);
    const ctx = setup();
    await act(() => ctx.result.current.downloadMutation.mutateAsync());
    expect(api.triggerBlobDownload).toHaveBeenCalledWith(blob, "report.pdf");
    expect(ctx.setActionFeedback).toHaveBeenCalledWith(null);
    expect(ctx.setActionRequestId).toHaveBeenCalledWith(null);
  });

  it("falls back to a generated filename", async () => {
    const blob = new Blob(["x"]);
    api.downloadDocumentFile.mockResolvedValue(blob);
    const ctx = setup({ filename: "   " });
    await act(() => ctx.result.current.downloadMutation.mutateAsync());
    expect(api.triggerBlobDownload).toHaveBeenCalledWith(
      blob,
      "document-doc-1",
    );
  });

  it("falls back to a generated filename without detail", async () => {
    api.downloadDocumentFile.mockResolvedValue(new Blob(["x"]));
    const ctx = setup(null);
    await act(() => ctx.result.current.downloadMutation.mutateAsync());
    expect(api.triggerBlobDownload.mock.calls[0][1]).toBe("document-doc-1");
  });

  it("reports download errors with the request id", async () => {
    api.downloadDocumentFile.mockRejectedValue(conflict());
    const ctx = setup();
    await act(async () => {
      await ctx.result.current.downloadMutation.mutateAsync().catch(() => null);
    });
    expect(ctx.setActionRequestId).toHaveBeenCalledWith("req-409");
    expect(api.triggerBlobDownload).not.toHaveBeenCalled();
  });
});

describe("language and OCR overrides", () => {
  it("saves a language override, closes the editor and invalidates detail", async () => {
    api.overrideDocumentLanguage.mockResolvedValue({});
    const ctx = setup();
    await act(() =>
      ctx.result.current.langOverrideMutation.mutateAsync({ language: "de" }),
    );
    expect(api.overrideDocumentLanguage).toHaveBeenCalledWith("doc-1", {
      language: "de",
    });
    expect(ctx.setLangOverrideOpen).toHaveBeenCalledWith(false);
    expect(ctx.setActionFeedback).toHaveBeenCalledWith("feedbackLangSaved");
    expect(ctx.invalidate).toHaveBeenCalledWith({
      queryKey: expect.arrayContaining(["doc-1"]),
    });
  });

  it("reports language override errors", async () => {
    api.overrideDocumentLanguage.mockRejectedValue(conflict());
    const ctx = setup();
    await act(async () => {
      await ctx.result.current.langOverrideMutation
        .mutateAsync({ language: null })
        .catch(() => null);
    });
    expect(ctx.setActionRequestId).toHaveBeenCalledWith("req-409");
    expect(ctx.setLangOverrideOpen).not.toHaveBeenCalled();
  });

  it("saves OCR configuration and reports errors", async () => {
    api.configureDocumentOcr.mockResolvedValue({});
    const ctx = setup();
    await act(() =>
      ctx.result.current.ocrConfigMutation.mutateAsync({
        ocr_languages: ["en"],
      }),
    );
    expect(api.configureDocumentOcr).toHaveBeenCalledWith("doc-1", {
      ocr_languages: ["en"],
    });
    expect(ctx.setOcrLangOverrideOpen).toHaveBeenCalledWith(false);
    expect(ctx.setActionFeedback).toHaveBeenCalledWith("feedbackOcrSaved");

    api.configureDocumentOcr.mockRejectedValue(conflict());
    await act(async () => {
      await ctx.result.current.ocrConfigMutation
        .mutateAsync({ ocr_languages: null })
        .catch(() => null);
    });
    expect(ctx.setActionRequestId).toHaveBeenLastCalledWith("req-409");
  });
});

describe("qualityMutation and saveQualityMetadata", () => {
  it("builds a trimmed payload from the drafts and detail defaults", async () => {
    api.updateDocumentTrustStatus.mockResolvedValue({});
    const ctx = setup({
      trust_status: "trusted",
      review_status: "current",
      version_label: "v1",
      effective_date: "2026-01-01",
      stale_after_days: 30,
      superseded_by_document_id: "doc-0",
    });
    await act(() => ctx.result.current.saveQualityMetadata());
    expect(api.updateDocumentTrustStatus).toHaveBeenCalledWith("doc-1", {
      trust_status: "trusted",
      quality_state: "verified",
      quality_notes: "notes",
      quality_owner_id: "owner",
      quality_reviewer_id: "reviewer",
      review_status: "current",
      review_owner_id: "owner",
      review_due_date: "2026-02-01",
      expiry_date: null,
      trust_level: "high",
      version_label: "v1",
      review_date: "2026-01-15",
      effective_date: "2026-01-01",
      stale_after_days: 30,
      superseded_by_document_id: "doc-0",
    });
    expect(ctx.setActionFeedback).toHaveBeenCalledWith("feedbackQualitySaved");
  });

  it("defaults missing detail fields", async () => {
    api.updateDocumentTrustStatus.mockResolvedValue({});
    const ctx = setup({});
    await act(() => ctx.result.current.saveQualityMetadata());
    expect(api.updateDocumentTrustStatus.mock.calls[0][1]).toMatchObject({
      trust_status: "current",
      review_status: null,
      version_label: null,
      effective_date: null,
      stale_after_days: null,
      superseded_by_document_id: null,
    });
  });

  it("sends nulls for blank drafts", async () => {
    api.updateDocumentTrustStatus.mockResolvedValue({});
    const ctx = setup(
      {},
      {
        qualityNotesDraft: "  ",
        qualityOwnerDraft: "",
        qualityReviewerDraft: " ",
        qualityDueDateDraft: "",
        qualityExpiryDateDraft: "2027-01-01",
        qualityReviewDateDraft: "",
        qualityTrustLevelDraft: "",
      },
    );
    await act(() => ctx.result.current.saveQualityMetadata());
    expect(api.updateDocumentTrustStatus.mock.calls[0][1]).toMatchObject({
      quality_notes: null,
      quality_owner_id: null,
      quality_reviewer_id: null,
      review_owner_id: null,
      review_due_date: null,
      expiry_date: "2027-01-01",
      trust_level: null,
      review_date: null,
    });
  });

  it("does nothing without detail", async () => {
    const ctx = setup(null);
    await act(() => ctx.result.current.saveQualityMetadata());
    expect(api.updateDocumentTrustStatus).not.toHaveBeenCalled();
  });

  it("does nothing while a save is pending", async () => {
    let resolve: (value: unknown) => void = () => undefined;
    api.updateDocumentTrustStatus.mockReturnValue(
      new Promise((r) => {
        resolve = r;
      }),
    );
    const ctx = setup({});
    act(() => {
      void ctx.result.current.saveQualityMetadata();
    });
    await waitFor(() =>
      expect(ctx.result.current.qualityMutation.isPending).toBe(true),
    );
    await act(() => ctx.result.current.saveQualityMetadata());
    expect(api.updateDocumentTrustStatus).toHaveBeenCalledTimes(1);
    await act(async () => {
      resolve({});
    });
  });

  it("reports save errors", async () => {
    api.updateDocumentTrustStatus.mockRejectedValue(conflict());
    const ctx = setup({});
    await act(async () => {
      await ctx.result.current.saveQualityMetadata().catch(() => null);
    });
    expect(ctx.setActionRequestId).toHaveBeenCalledWith("req-409");
  });
});
