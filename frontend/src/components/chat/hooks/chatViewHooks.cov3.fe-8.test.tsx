import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ChatTurn } from "@/components/chat/chat-types";
import { useAgentRunStream } from "@/components/chat/hooks/useAgentRunStream";
import { useAgentRunTimeline } from "@/components/chat/hooks/useAgentRunTimeline";
import { useChatSourceQueries } from "@/components/chat/hooks/useChatSourceQueries";
import { useChatStream } from "@/components/chat/hooks/useChatStream";
import { useCitationPanel } from "@/components/chat/hooks/useCitationPanel";
import { useThreadScroll } from "@/components/chat/hooks/useThreadScroll";
import { getAgentRun } from "@/lib/api/agent";
import { queryChat, type ChatCitationResponse } from "@/lib/api/chat";
import { downloadDocumentFile } from "@/lib/api/documents";
import { openEventStream } from "@/lib/api/events";

const api = vi.hoisted(() => ({
  listDocuments: vi.fn(),
  fetchAllCollectionDocuments: vi.fn(),
  triggerBlobDownload: vi.fn(),
}));

vi.mock("@/lib/api/agent", () => ({
  getAgentRun: vi.fn(),
  decideAgentRunApproval: vi.fn(),
}));
vi.mock("@/lib/api/chat", () => ({ queryChat: vi.fn() }));
vi.mock("@/lib/api/documents", () => ({
  listDocuments: (...args: unknown[]) => api.listDocuments(...args),
  downloadDocumentFile: vi.fn(),
}));
vi.mock("@/lib/api/connectors", () => ({
  listAvailableConnectorConnections: vi.fn(async () => ({ items: [] })),
}));
vi.mock("@/lib/api/events", () => ({
  agentRunStreamPath: (runId: string) => `/agent/runs/${runId}/stream`,
  openEventStream: vi.fn(),
}));
vi.mock("@/components/collections/collection-documents", () => ({
  fetchAllCollectionDocuments: (id: string) =>
    api.fetchAllCollectionDocuments(id),
}));
vi.mock("@/components/collections/useCollectionSearchList", () => ({
  useCollectionSearchList: () => ({
    query: {},
    items: [],
    total: 0,
    hasMore: false,
    isLoadingMore: false,
    loadMore: vi.fn(),
    setSearch: vi.fn(),
  }),
}));
vi.mock("@/components/chat/chat-format", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/chat/chat-format")>()),
  triggerBlobDownload: (...args: unknown[]) => api.triggerBlobDownload(...args),
}));
vi.mock("@/lib/use-chat-websocket", () => ({
  useChatWebSocket: () => ({
    phase: "idle",
    partialAnswer: "",
    finalResponse: null,
    error: null,
    isPending: false,
    timelineSteps: [],
    sendQuery: vi.fn(),
    cancel: vi.fn(),
    reset: vi.fn(),
  }),
}));

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("useThreadScroll without a container", () => {
  it("ignores scrolling and still loads older pages", async () => {
    const loadOlder = vi.fn(async () => true);
    const { result } = renderHook(() =>
      useThreadScroll({
        containerRef: { current: null },
        activeSessionId: "s-1",
        turnCount: 0,
        firstTurnId: null,
        pendingQuestion: "Q",
        canLoadOlder: true,
        loadOlder,
      }),
    );
    result.current.onScroll();
    result.current.followIfAtBottom();
    expect(loadOlder).not.toHaveBeenCalled();
    await expect(result.current.loadOlderAnchored()).resolves.toBe(true);
    expect(loadOlder).toHaveBeenCalledTimes(1);
    expect(result.current.isAtBottom()).toBe(true);
  });

  it("only unregisters the scroll callback that is still current", () => {
    const element = document.createElement("div");
    const { result } = renderHook(() =>
      useThreadScroll({
        containerRef: { current: element },
        activeSessionId: "s-1",
        turnCount: 1,
        firstTurnId: "t-1",
        pendingQuestion: null,
        canLoadOlder: false,
        loadOlder: async () => false,
      }),
    );
    const first = vi.fn();
    const second = vi.fn();
    const removeFirst = result.current.registerScrollToEnd(first);
    const removeSecond = result.current.registerScrollToEnd(second);
    removeFirst();
    result.current.followIfAtBottom();
    expect(second).toHaveBeenCalledTimes(1);
    removeSecond();
    result.current.followIfAtBottom();
    expect(second).toHaveBeenCalledTimes(1);
    expect(first).not.toHaveBeenCalled();
  });
});

describe("useAgentRunStream", () => {
  const encoder = new TextEncoder();

  function streamResponse(
    start: (controller: ReadableStreamDefaultController<Uint8Array>) => void,
  ) {
    return {
      ok: true,
      body: new ReadableStream<Uint8Array>({ start }),
    } as unknown as Response;
  }

  beforeEach(() => {
    vi.stubEnv("NEXT_PUBLIC_REALTIME_ENABLED", "true");
  });

  it("skips keep-alive comments and cancels the pending refetch on unmount", async () => {
    vi.mocked(openEventStream).mockResolvedValue(
      streamResponse((controller) => {
        controller.enqueue(encoder.encode(": keep-alive\n\n"));
        controller.enqueue(
          encoder.encode("event: agent.step.started\ndata: {}\n\n"),
        );
      }),
    );
    const client = new QueryClient();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const clear = vi.spyOn(globalThis, "clearTimeout");
    const view = renderHook(() => useAgentRunStream("run-1", true), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    });
    await waitFor(() => expect(view.result.current).toBe("streaming"));
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    clear.mockClear();
    view.unmount();
    expect(clear).toHaveBeenCalled();
    await new Promise((resolve) => setTimeout(resolve, 260));
    expect(invalidate).not.toHaveBeenCalled();
    clear.mockRestore();
  });

  it("falls back when the stream cannot be opened", async () => {
    vi.mocked(openEventStream).mockRejectedValue(new Error("offline"));
    const { result } = renderHook(() => useAgentRunStream("run-1", true), {
      wrapper,
    });
    await waitFor(() => expect(result.current).toBe("fallback"));
  });

  it("drops a failure that arrives after unmounting", async () => {
    let reject: (error: unknown) => void = () => {};
    vi.mocked(openEventStream).mockReturnValue(
      new Promise<Response>((_, fail) => {
        reject = fail;
      }),
    );
    const view = renderHook(() => useAgentRunStream("run-1", true), {
      wrapper,
    });
    const signal = vi.mocked(openEventStream).mock.calls[0][1]?.signal;
    view.unmount();
    await act(async () => {
      reject(new Error("aborted"));
    });
    expect(signal?.aborted).toBe(true);
    expect(view.result.current).toBe("idle");
  });
});

describe("useAgentRunTimeline without a selected run", () => {
  it("requests an empty id only when refetched by hand", async () => {
    vi.mocked(getAgentRun).mockRejectedValue(new Error("not found"));
    const { result } = renderHook(
      () => useAgentRunTimeline({ selectedCitationTurn: null }),
      { wrapper },
    );
    expect(result.current.selectedAgentRunId).toBeNull();
    expect(getAgentRun).not.toHaveBeenCalled();
    await act(async () => {
      await result.current.selectedAgentRunQuery.refetch();
    });
    expect(getAgentRun).toHaveBeenCalledWith("");
  });

  it("copes with a cached run that has no status", () => {
    vi.stubEnv("NEXT_PUBLIC_REALTIME_ENABLED", "true");
    vi.mocked(openEventStream).mockReturnValue(new Promise<Response>(() => {}));
    vi.mocked(getAgentRun).mockReturnValue(new Promise(() => {}));
    const client = new QueryClient();
    client.setQueryData(["agent", "run", "run-1"], { run_id: "run-1" });
    renderHook(
      () =>
        useAgentRunTimeline({
          selectedCitationTurn: {
            response: { agent_run_id: "run-1" },
          } as unknown as ChatTurn,
        }),
      {
        wrapper: ({ children }: { children: ReactNode }) => (
          <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
      },
    );
    // A run without a status counts as still running, so it is followed.
    expect(openEventStream).toHaveBeenCalledWith(
      "/agent/runs/run-1/stream",
      expect.anything(),
    );
  });
});

describe("useCitationPanel edge cases", () => {
  function citation(overrides: Partial<ChatCitationResponse>) {
    return {
      document_id: "doc-1",
      chunk_id: "",
      filename: "  ",
      page_number: null,
      score: null,
      similarity_score: null,
      rerank_score: null,
      text_snippet: null,
      ...overrides,
    } as ChatCitationResponse;
  }

  it("names a download after the document when the filename is blank", async () => {
    const blob = new Blob(["x"]);
    vi.mocked(downloadDocumentFile).mockResolvedValue(blob);
    const { result } = renderHook(
      () => useCitationPanel({ activeSessionId: "s 1" }),
      { wrapper },
    );
    act(() => result.current.citationDownloadMutation.mutate(citation({})));
    await waitFor(() =>
      expect(api.triggerBlobDownload).toHaveBeenCalledWith(
        blob,
        "document-doc-1",
      ),
    );
  });

  it("keeps the answer's numbers and relates citations of the same file", () => {
    const { result } = renderHook(
      () => useCitationPanel({ activeSessionId: "s 1" }),
      { wrapper },
    );
    const citations = [
      citation({ chunk_id: "a" }),
      citation({ document_id: "doc-2", chunk_id: "b" }),
      citation({ chunk_id: "c" }),
    ];
    act(() =>
      result.current.setPreviewCitationSet({ citations, initialIndex: 2 }),
    );
    expect(result.current.previewCitationIndex).toBe(2);
    expect(result.current.activePreviewCitationKey).toBe("doc-1:c:2");
    expect(result.current.relatedPreviewCitations).toEqual([
      { citation: citations[0], index: 0 },
    ]);

    // A citation of a whole file has no chunk.
    const whole = citation({ chunk_id: undefined });
    act(() =>
      result.current.setPreviewCitationSet({
        citations: [whole],
        initialIndex: 0,
      }),
    );
    expect(result.current.activePreviewCitationKey).toBe("doc-1::0");
    // The opened file leads back to this chat, not to an empty one.
    expect(result.current.activePreviewCitationSourceHref).toBe(
      "/documents/doc-1?back=%2Fchat%3Fsession_id%3Ds%25201",
    );
  });
});

describe("useChatSourceQueries partial data", () => {
  it("skips unindexed rows and collections without items", async () => {
    api.listDocuments.mockResolvedValue({
      items: [
        { document_id: "d-ok", filename: "a.pdf", status: "indexed" },
        { document_id: "d-bad", filename: "b.pdf", status: "failed" },
      ],
      total: 2,
      limit: 30,
      offset: 0,
    });
    api.fetchAllCollectionDocuments.mockImplementation(async (id: string) =>
      id === "col-empty"
        ? {}
        : {
            items: [
              { document_id: "c-ok", status: "indexed" },
              { document_id: "c-bad", status: "processing" },
            ],
          },
    );
    const { result } = renderHook(
      () =>
        useChatSourceQueries({
          scopeMode: "collection",
          selectedCollectionIds: ["col-empty", "col-a"],
          documentSearchQuery: "",
        }),
      { wrapper },
    );
    await waitFor(() =>
      expect(result.current.collectionDocumentIdSet?.size).toBe(1),
    );
    expect([...result.current.collectionDocumentIdSet!]).toEqual(["c-ok"]);
    await waitFor(() =>
      expect(result.current.composerIndexedDocuments).toHaveLength(2),
    );
    expect(result.current.composerIndexedDocuments[0].updated_at).toBeNull();
    expect([...result.current.indexedDocumentIdSet]).toEqual(["d-ok"]);
  });
});

describe("useChatStream HTTP context defaults", () => {
  it("reports a null scope label and session when none were sent", async () => {
    vi.mocked(queryChat).mockResolvedValue({
      message_id: "m-1",
    } as unknown as Awaited<ReturnType<typeof queryChat>>);
    const onCompleted = vi.fn();
    const { result } = renderHook(
      () =>
        useChatStream({ onCompleted, onFailed: vi.fn(), onAborted: vi.fn() }),
      { wrapper },
    );
    act(() => result.current.send({ question: "Q", rerank: true }));
    await waitFor(() =>
      expect(onCompleted).toHaveBeenCalledWith(
        { message_id: "m-1" },
        { question: "Q", sessionId: null, scopeLabel: null },
      ),
    );
  });
});
