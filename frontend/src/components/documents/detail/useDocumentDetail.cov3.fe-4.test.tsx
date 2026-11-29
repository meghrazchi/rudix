import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getDocument: vi.fn(),
  getDocumentChunks: vi.fn(),
}));

vi.mock("@/lib/api/documents", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/documents")>()),
  getDocument: mocks.getDocument,
  getDocumentChunks: mocks.getDocumentChunks,
}));
vi.mock("next/navigation", () => ({
  useSearchParams: () => ({ get: () => null }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/",
}));
vi.mock("@/lib/use-document-status-polling", () => ({
  useDocumentStatusPolling: () => ({ data: undefined, dataUpdatedAt: 0 }),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));

import { useDocumentDetail } from "@/components/documents/detail/useDocumentDetail";
import enMessages from "@/i18n/messages/en.json";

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

beforeEach(() => {
  mocks.getDocument.mockResolvedValue({
    document_id: "doc-1",
    filename: "r.pdf",
    file_type: "pdf",
    status: "indexed",
    updated_at: "2026-01-01T00:00:00Z",
    chunk_count: 0,
    page_count: 1,
    lifecycle_timeline: [],
    error_message: null,
    error_details: null,
  });
  mocks.getDocumentChunks.mockResolvedValue({ items: [], total: 0 });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("useDocumentDetail copy feedback timers", () => {
  it("does not let a stale timer change newer feedback", async () => {
    Object.assign(navigator, {
      clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
    });
    const { result } = renderHook(() => useDocumentDetail("doc-1"), {
      wrapper: wrapperFactory(),
    });
    await waitFor(() => expect(result.current.detail).toBeDefined());
    vi.useFakeTimers();

    await act(async () => {
      await result.current.copyMetadataValue("abc", "checksum");
    });
    act(() => {
      vi.advanceTimersByTime(100);
    });
    // keep the first copy's timers alive to simulate a late callback
    vi.spyOn(window, "clearTimeout").mockImplementation(() => {});
    await act(async () => {
      await result.current.copyMetadataValue("def", "document-id");
    });

    // first copy's fade timer fires at 900 ms
    act(() => {
      vi.advanceTimersByTime(850);
    });
    expect(result.current.copyFeedback).toEqual({
      field: "document-id",
      fading: false,
    });

    // second fade at 1000 ms, then the first copy's clear timer at 1450 ms
    act(() => {
      vi.advanceTimersByTime(520);
    });
    expect(result.current.copyFeedback).toEqual({
      field: "document-id",
      fading: true,
    });

    act(() => {
      vi.advanceTimersByTime(200);
    });
    expect(result.current.copyFeedback).toBeNull();
  });
});
