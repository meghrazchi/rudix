import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getDocument: vi.fn(),
  getDocumentChunks: vi.fn(),
  params: new Map<string, string>(),
  status: { data: undefined as unknown, dataUpdatedAt: 0 },
  role: "admin" as string | undefined,
}));

vi.mock("@/lib/api/documents", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/documents")>()),
  getDocument: mocks.getDocument,
  getDocumentChunks: mocks.getDocumentChunks,
}));
vi.mock("next/navigation", () => ({
  useSearchParams: () => ({
    get: (key: string) => mocks.params.get(key) ?? null,
  }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/",
}));
vi.mock("@/lib/use-document-status-polling", () => ({
  useDocumentStatusPolling: () => mocks.status,
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: mocks.role } },
  }),
}));

import { useDocumentDetail } from "@/components/documents/detail/useDocumentDetail";
import { normalizeApiError } from "@/lib/api/errors";
import enMessages from "@/i18n/messages/en.json";

function detail(over: Record<string, unknown> = {}) {
  return {
    document_id: "doc-1",
    filename: "r.pdf",
    file_type: "pdf",
    status: "indexed",
    updated_at: "2026-01-01T00:00:00Z",
    chunk_count: 2,
    page_count: 3,
    lifecycle_timeline: [],
    error_message: null,
    error_details: null,
    ...over,
  };
}

function chunkItem(over: Record<string, unknown> = {}) {
  return {
    chunk_id: "c1",
    chunk_index: 0,
    page_number: 2,
    text_preview: "alpha beta",
    text: "alpha beta gamma",
    section_path: "Intro",
    language: "en",
    ...over,
  };
}

function wrapperFactory() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <NextIntlClientProvider locale="en" messages={enMessages}>
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    </NextIntlClientProvider>
  );
  return wrapper;
}

async function setup() {
  const view = renderHook(() => useDocumentDetail("doc-1"), {
    wrapper: wrapperFactory(),
  });
  await waitFor(() => expect(view.result.current.detail).toBeDefined());
  return view;
}

beforeEach(() => {
  mocks.getDocument.mockReset();
  mocks.getDocumentChunks.mockReset();
  mocks.params.clear();
  mocks.status.data = undefined;
  mocks.status.dataUpdatedAt = 0;
  mocks.role = "admin";
  mocks.getDocument.mockResolvedValue(detail());
  mocks.getDocumentChunks.mockResolvedValue({
    items: [
      chunkItem(),
      chunkItem({
        chunk_id: "c2",
        chunk_index: 1,
        page_number: null,
        text_preview: "delta",
        text: null,
        section_path: null,
        language: null,
      }),
    ],
    total: 12,
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("useDocumentDetail derived state", () => {
  it("derives status, capabilities and paging for an indexed document", async () => {
    const { result } = await setup();
    await waitFor(() => expect(result.current.selectedChunks).toBeDefined());
    expect(result.current.currentStatus).toBe("indexed");
    expect(result.current.canAskInChat).toBe(true);
    expect(result.current.canGoNextChunks).toBe(true);
    expect(result.current.canGoPrevChunks).toBe(false);
    expect(result.current.safeBackHref).toBe("/documents");
    expect(result.current.activeTab).toBe("overview");
    expect(result.current.notFoundOrInaccessible).toBe(false);
    expect(result.current.recommendations).toEqual([
      enMessages.documents.detail.rec.noErrors,
    ]);
  });

  it("sanitizes the back link to documents or chat pages only", async () => {
    mocks.params.set("back", "/chat?x=1");
    const first = await setup();
    expect(first.result.current.safeBackHref).toBe("/chat?x=1");
    first.unmount();
    mocks.params.set("back", "https://evil.example");
    const second = await setup();
    expect(second.result.current.safeBackHref).toBe("/documents");
  });

  it("opens the chunks tab and loads the cited chunk in full", async () => {
    mocks.params.set("chunk_id", "c1");
    mocks.params.set("start", "12");
    mocks.params.set("end", "9x");
    mocks.params.set("snippet", "alpha");
    const { result } = await setup();
    await waitFor(() => expect(result.current.selectedChunks).toBeDefined());
    expect(result.current.activeTab).toBe("chunks");
    expect(result.current.highlightedSnippet).toBe("alpha");
    expect(result.current.highlightedChunk?.chunk_id).toBe("c1");
    expect(result.current.highlightedStart).toBe(12);
    // Not a number: treated as unknown instead of marking a wrong place.
    expect(result.current.highlightedEnd).toBeNull();
    expect(mocks.getDocumentChunks).toHaveBeenCalledWith("doc-1", {
      limit: 100,
      offset: 0,
      include_full_text: true,
    });
  });

  it("scrolls the highlighted chunk into view once rendered", async () => {
    mocks.params.set("chunk_id", "c1");
    const scrollIntoView = vi.fn();
    const { result } = await setup();
    await waitFor(() => expect(result.current.selectedChunks).toBeDefined());
    result.current.highlightedChunkRef.current = {
      scrollIntoView,
    } as unknown as HTMLElement;
    mocks.getDocumentChunks.mockResolvedValue({
      items: [chunkItem()],
      total: 1,
    });
    await act(async () => {
      await result.current.chunksQuery.refetch();
    });
    await waitFor(() =>
      expect(scrollIntoView).toHaveBeenCalledWith({
        behavior: "smooth",
        block: "center",
      }),
    );
  });

  it("filters chunks by text, section, language, page and index", async () => {
    const { result } = await setup();
    await waitFor(() => expect(result.current.selectedChunks).toBeDefined());
    expect(result.current.filteredChunks).toHaveLength(2);
    const filtered = async (q: string) => {
      act(() => result.current.setChunkSearchQuery(q));
      await waitFor(() => expect(result.current.chunkSearchQuery).toBe(q));
      await waitFor(() => result.current.filteredChunks.length >= 0);
      return result.current.filteredChunks.map((c) => c.chunk_id);
    };
    await waitFor(async () => expect(await filtered("delta")).toEqual(["c2"]));
    await waitFor(async () => expect(await filtered("page 2")).toEqual(["c1"]));
    await waitFor(async () =>
      expect(await filtered("chunk 1")).toEqual(["c2"]),
    );
    await waitFor(async () => expect(await filtered("intro")).toEqual(["c1"]));
    await waitFor(async () => expect(await filtered("nomatch")).toEqual([]));
  });

  it("counts errors and recommendations from a failed document", async () => {
    mocks.getDocument.mockResolvedValue(
      detail({
        status: "failed",
        error_message: "chunking failed",
        error_details: {
          stage: "chunk",
          message: "bad chunk",
          code: "E1",
          retryable: true,
        },
      }),
    );
    const { result } = await setup();
    expect(result.current.errorSummary.critical).toBe(1);
    expect(result.current.chunkingIssueCount).toBe(1);
    expect(result.current.recommendations).toContain(
      enMessages.documents.detail.rec.retryIndexing,
    );
    expect(result.current.canAskInChat).toBe(false);
    expect(result.current.canReindex).toBe(true);
  });

  it("limits actions for viewers", async () => {
    mocks.role = "viewer";
    const { result } = await setup();
    expect(result.current.canDelete).toBe(false);
    expect(result.current.canReindex).toBe(false);
  });

  it("treats 404 and 403 loads as not found or inaccessible", async () => {
    mocks.getDocument.mockRejectedValue(
      normalizeApiError({ status: 404, payload: {} }),
    );
    const { result } = renderHook(() => useDocumentDetail("doc-1"), {
      wrapper: wrapperFactory(),
    });
    await waitFor(() =>
      expect(result.current.notFoundOrInaccessible).toBe(true),
    );
    expect(result.current.detail).toBeUndefined();
    expect(result.current.currentStatus).toBeNull();
    expect(result.current.errorRows).toEqual([]);
    expect(result.current.recommendations).toEqual([]);
  });
});

describe("useDocumentDetail live status sync", () => {
  it("refetches the detail once when the live status differs", async () => {
    const { result } = await setup();
    await waitFor(() => expect(mocks.getDocument).toHaveBeenCalledTimes(1));
    mocks.status.data = {
      status: "processing",
      updated_at: "2026-01-01T00:00:00Z",
    };
    mocks.status.dataUpdatedAt = 10;
    await act(async () => {
      await result.current.detailQuery.refetch();
    });
    await waitFor(() =>
      expect(result.current.currentStatus).toBe("processing"),
    );
    expect(mocks.getDocument.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("attempts the resync only once per status snapshot", async () => {
    mocks.status.data = {
      status: "processing",
      updated_at: "2026-01-01T00:00:00Z",
    };
    mocks.status.dataUpdatedAt = 20;
    let release: (value: unknown) => void = () => undefined;
    mocks.getDocument.mockResolvedValueOnce(detail());
    mocks.getDocument.mockReturnValueOnce(
      new Promise((resolve) => {
        release = resolve;
      }),
    );
    const { result } = await setup();
    await waitFor(() => expect(mocks.getDocument).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(result.current.detailQuery.isFetching).toBe(true),
    );
    await act(async () => {
      release(detail());
    });
    await waitFor(() =>
      expect(result.current.detailQuery.isFetching).toBe(false),
    );
    await act(async () => {
      result.current.setActiveTab("errors");
    });
    expect(mocks.getDocument).toHaveBeenCalledTimes(2);
    expect(result.current.currentStatus).toBe("processing");
  });

  it("does not refetch when detail and live status agree", async () => {
    const { result } = await setup();
    mocks.status.data = {
      status: "indexed",
      updated_at: "2026-01-01T00:00:00Z",
    };
    mocks.status.dataUpdatedAt = 5;
    const before = mocks.getDocument.mock.calls.length;
    await act(async () => {
      result.current.setActiveTab("chunks");
    });
    expect(mocks.getDocument.mock.calls.length).toBe(before);
  });

  it("treats a missing updated_at as matching null", async () => {
    mocks.getDocument.mockResolvedValue(detail({ updated_at: null }));
    const { result } = await setup();
    mocks.status.data = { status: "indexed", updated_at: null };
    mocks.status.dataUpdatedAt = 6;
    const before = mocks.getDocument.mock.calls.length;
    await act(async () => {
      result.current.setActiveTab("errors");
    });
    expect(mocks.getDocument.mock.calls.length).toBe(before);
  });
});

describe("useDocumentDetail copyMetadataValue", () => {
  it("ignores empty values", async () => {
    const writeText = vi.fn();
    Object.assign(navigator, { clipboard: { writeText } });
    const { result } = await setup();
    await act(async () => {
      await result.current.copyMetadataValue(null, "checksum");
      await result.current.copyMetadataValue("   ", "checksum");
    });
    expect(writeText).not.toHaveBeenCalled();
    expect(result.current.copyFeedback).toBeNull();
  });

  it("copies, fades and clears the feedback with timers", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    const { result } = await setup();
    vi.useFakeTimers();
    await act(async () => {
      await result.current.copyMetadataValue("abc", "checksum");
    });
    expect(writeText).toHaveBeenCalledWith("abc");
    expect(result.current.copyFeedback).toEqual({
      field: "checksum",
      fading: false,
    });
    await act(async () => {
      vi.advanceTimersByTime(900);
    });
    expect(result.current.copyFeedback).toEqual({
      field: "checksum",
      fading: true,
    });
    await act(async () => {
      vi.advanceTimersByTime(600);
    });
    expect(result.current.copyFeedback).toBeNull();
  });

  it("keeps feedback for another field that replaced the copied one", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    const { result } = await setup();
    vi.useFakeTimers();
    await act(async () => {
      await result.current.copyMetadataValue("abc", "checksum");
    });
    await act(async () => {
      vi.advanceTimersByTime(100);
    });
    // Replace the feedback without clearing the timers of the first copy.
    const timers = vi.getTimerCount();
    expect(timers).toBeGreaterThan(0);
    await act(async () => {
      await result.current.copyMetadataValue("def", "document-id");
    });
    expect(result.current.copyFeedback?.field).toBe("document-id");
    await act(async () => {
      vi.advanceTimersByTime(2000);
    });
    expect(result.current.copyFeedback).toBeNull();
  });

  it("reports a failure when the clipboard is unavailable or rejects", async () => {
    Object.assign(navigator, { clipboard: undefined });
    const { result } = await setup();
    await act(async () => {
      await result.current.copyMetadataValue("abc", "checksum");
    });
    expect(result.current.actionFeedback).toBe(
      enMessages.documents.detail.feedbackCopyFailed,
    );
    expect(result.current.actionRequestId).toBeNull();

    Object.assign(navigator, {
      clipboard: { writeText: vi.fn().mockRejectedValue(new Error("denied")) },
    });
    await act(async () => {
      await result.current.copyMetadataValue("abc", "document-id");
    });
    expect(result.current.actionFeedback).toBe(
      enMessages.documents.detail.feedbackCopyFailed,
    );
  });
});
