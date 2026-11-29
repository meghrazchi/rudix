import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ChatTurn } from "@/components/chat/chat-types";
import { useChatFeedback } from "@/components/chat/hooks/useChatFeedback";
import { useChatHistoryPages } from "@/components/chat/hooks/useChatHistoryPages";
import { useChatOverlays } from "@/components/chat/hooks/useChatOverlays";
import {
  readPersistedChatSettings,
  removeLegacyChatSettings,
} from "@/components/chat/hooks/useChatSettings";
import {
  useChatTurnHandlers,
  type ChatTurnHandlerDeps,
} from "@/components/chat/hooks/useChatTurnHandlers";
import { useContextModal } from "@/components/chat/hooks/useContextModal";
import { listChatSessionMessages } from "@/lib/api/chat";
import { listDocuments } from "@/lib/api/documents";
import { submitMessageFeedback } from "@/lib/api/feedback";

vi.mock("@/lib/api/chat", () => ({ listChatSessionMessages: vi.fn() }));
vi.mock("@/lib/api/documents", () => ({ listDocuments: vi.fn() }));
vi.mock("@/lib/api/feedback", () => ({
  submitMessageFeedback: vi.fn(),
  deleteMessageFeedback: vi.fn(),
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
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("useChatFeedback trust panel report", () => {
  type Variables = Parameters<
    ReturnType<typeof useChatFeedback>["trustPanelFeedbackMutation"]["mutate"]
  >[0];

  beforeEach(() => {
    vi.mocked(submitMessageFeedback).mockResolvedValue({
      message_id: "m-1",
      rating: "down",
    } as unknown as Awaited<ReturnType<typeof submitMessageFeedback>>);
  });

  it("sends diagnostics, stores the result and closes the dialog", async () => {
    const { result } = renderHook(() => useChatFeedback(), { wrapper });
    act(() => {
      result.current.setTrustPanelFeedbackMessageId("m-1");
      result.current.setTrustPanelFeedbackContext({
        warnings: [],
        traceId: "t-1",
        trustScore: 0.4,
        trustLevel: "low",
      });
    });
    const citations = Array.from({ length: 22 }, (_, i) => ({
      document_id: `d-${i}`,
      chunk_id: `c-${i}`,
      filename: `f-${i}.pdf`,
      score: 0.5,
      text_snippet: "private",
    }));

    act(() =>
      result.current.trustPanelFeedbackMutation.mutate({
        messageId: "m-1",
        category: null,
        comment: "wrong",
        selectedCitationIds: ["c-1"],
        traceId: "t-1",
        trustScore: 0.4,
        trustLevel: "low",
        citations,
        debug: { llm_model: "model-x" },
        trustMetadata: { confidence: { a: 1 }, retrieval: { b: 2 } },
      } as unknown as Variables),
    );

    await waitFor(() =>
      expect(result.current.feedbackByMessageId["m-1"]?.rating).toBe("down"),
    );
    expect(result.current.trustPanelFeedbackMessageId).toBeNull();
    expect(result.current.trustPanelFeedbackContext).toBeNull();
    const [messageId, payload] = vi.mocked(submitMessageFeedback).mock.calls[0];
    expect(messageId).toBe("m-1");
    expect(payload.diagnostics).toMatchObject({
      trust_metadata: { confidence: { a: 1 }, retrieval: { b: 2 } },
      trust_score: 0.4,
      trust_level: "low",
      trace_id: "t-1",
      selected_citation_ids: ["c-1"],
      model_name: "model-x",
    });
    const sent = (payload.diagnostics as { citations: unknown[] }).citations;
    expect(sent).toHaveLength(20);
    expect(sent[0]).toEqual({
      document_id: "d-0",
      chunk_id: "c-0",
      filename: "f-0.pdf",
      score: 0.5,
    });
  });

  it("omits diagnostics that are not available", async () => {
    const { result } = renderHook(() => useChatFeedback(), { wrapper });
    act(() =>
      result.current.trustPanelFeedbackMutation.mutate({
        messageId: "m-1",
        category: null,
        comment: null,
        selectedCitationIds: [],
        traceId: null,
        trustScore: null,
        trustLevel: null,
        citations: [],
        debug: null,
        trustMetadata: null,
      }),
    );
    await waitFor(() => expect(submitMessageFeedback).toHaveBeenCalled());
    const payload = vi.mocked(submitMessageFeedback).mock.calls[0][1];
    expect(payload.diagnostics).toEqual({
      trust_metadata: undefined,
      trust_score: undefined,
      trust_level: undefined,
      trace_id: undefined,
      selected_citation_ids: undefined,
      model_name: undefined,
      citations: [],
    });
  });
});

describe("useChatTurnHandlers", () => {
  function setup(openTrustPanelMessageId: string | null = null) {
    const deps = {
      session: { setSelectedResponseMessageId: vi.fn() },
      panel: {
        setIsKnowledgeHubOpen: vi.fn(),
        setPreviewCitationSet: vi.fn(),
      },
      feedback: {
        feedbackByMessageId: {},
        feedbackDeleteMutation: { mutate: vi.fn() },
        feedbackSubmitMutation: { mutate: vi.fn() },
        setFeedbackModalMessageId: vi.fn(),
      },
      overlays: {
        openTrustPanelMessageId,
        setOpenTrustPanelMessageId: vi.fn(),
        setCopiedMessageId: vi.fn(),
        setAnswerShareMessageId: vi.fn(),
      },
      regenerate: vi.fn(),
    };
    const view = renderHook(() =>
      useChatTurnHandlers(deps as unknown as ChatTurnHandlerDeps),
    );
    return { ...view, deps };
  }

  it("closes the trust panel that is already open", () => {
    const { result, deps } = setup("m-1");
    result.current.toggleTrustPanel("m-1");
    expect(deps.overlays.setOpenTrustPanelMessageId).toHaveBeenCalledWith(null);
    result.current.toggleTrustPanel("m-2");
    expect(deps.overlays.setOpenTrustPanelMessageId).toHaveBeenLastCalledWith(
      "m-2",
    );
  });

  it("copies the answer and clears the copied marker after two seconds", async () => {
    vi.useFakeTimers();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    const { result, deps } = setup();

    result.current.copyAnswer({
      question: "Q",
      response: {
        message_id: "m-1",
        answer: "The answer.",
        citations: [],
        created_at: "2026-05-14T10:00:00Z",
      },
    } as unknown as ChatTurn);
    await vi.advanceTimersByTimeAsync(0);
    expect(writeText.mock.calls[0][0]).toContain("The answer.");
    expect(deps.overlays.setCopiedMessageId).toHaveBeenLastCalledWith("m-1");
    await vi.advanceTimersByTimeAsync(2000);
    expect(deps.overlays.setCopiedMessageId).toHaveBeenLastCalledWith(null);
  });

  it("opens sharing and the knowledge hub for the chosen answer", () => {
    const { result, deps } = setup();
    result.current.shareAnswer("m-3");
    expect(deps.overlays.setAnswerShareMessageId).toHaveBeenCalledWith("m-3");
    result.current.openKnowledgeHub("m-4");
    expect(deps.session.setSelectedResponseMessageId).toHaveBeenCalledWith(
      "m-4",
    );
    expect(deps.panel.setIsKnowledgeHubOpen).toHaveBeenCalledWith(true);
    result.current.regenerate("Why?");
    expect(deps.regenerate).toHaveBeenCalledWith("Why?");
  });
});

describe("useContextModal", () => {
  it("reports an empty range and resets on Escape only", async () => {
    vi.mocked(listDocuments).mockResolvedValue({
      items: [],
      total: 0,
      limit: 8,
      offset: 0,
    } as unknown as Awaited<ReturnType<typeof listDocuments>>);
    const { result } = renderHook(() => useContextModal(), { wrapper });
    await waitFor(() =>
      expect(result.current.contextModalQuery.isSuccess).toBe(true),
    );
    expect(result.current.contextPageStartIndex).toBe(0);
    expect(result.current.contextPageEndIndex).toBe(0);
    expect(result.current.contextPageCount).toBe(1);

    act(() => {
      result.current.setIsContextModalOpen(true);
      result.current.setContextSearchQuery("tax");
      result.current.setContextPage(3);
    });
    act(() => {
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
    });
    expect(result.current.isContextModalOpen).toBe(true);
    expect(result.current.contextSearchQuery).toBe("tax");

    act(() => {
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    });
    expect(result.current.isContextModalOpen).toBe(false);
    expect(result.current.contextSearchQuery).toBe("");
    await waitFor(() =>
      expect(listDocuments).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 0, search: undefined }),
      ),
    );
  });
});

describe("useChatOverlays", () => {
  it("closes the trust panel with Escape", () => {
    const { result } = renderHook(() => useChatOverlays());
    result.current.trustPanelModalRef.current = document.createElement("div");
    act(() => result.current.setOpenTrustPanelMessageId("m-1"));
    act(() => {
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    });
    expect(result.current.openTrustPanelMessageId).toBeNull();
  });
});

describe("useChatHistoryPages", () => {
  it("prepends an older page to a thread that has no turns yet", async () => {
    vi.mocked(listChatSessionMessages).mockResolvedValue({
      items: [],
      total: null,
      limit: 100,
      offset: 0,
      next_cursor: null,
    });
    const setThreads = vi.fn();
    const { result } = renderHook(() =>
      useChatHistoryPages({
        activeSessionId: "s-1",
        setThreadsBySession: setThreads,
      }),
    );
    act(() =>
      result.current.recordHistoryPage("s-1", { nextCursor: "c-1", held: [] }),
    );
    await act(async () => {
      expect(await result.current.loadOlderMessages()).toBe(true);
    });
    const update = setThreads.mock.calls[0][0] as (
      previous: Record<string, unknown[]>,
    ) => Record<string, unknown[]>;
    expect(update({})).toEqual({ "s-1": [] });
    expect(result.current.hasOlderMessages).toBe(false);
  });
});

describe("persisted chat settings edge cases", () => {
  const key = "rudix.chat.settings.v1:org-1:u-1";

  beforeEach(() => {
    window.localStorage.clear();
  });

  it("rejects stored values that are not a settings object", () => {
    for (const raw of ["5", "null", "{broken"]) {
      window.localStorage.setItem(key, raw);
      expect(readPersistedChatSettings(key)).toBeNull();
    }
  });

  it("falls back to the default result count for a non-numeric value", () => {
    window.localStorage.setItem(key, JSON.stringify({ topK: "many" }));
    expect(readPersistedChatSettings(key)?.topK).toBe(5);
  });

  it("does nothing on the server", () => {
    window.localStorage.setItem("rudix.chat.settings.v1", "{}");
    const storage = window.localStorage;
    vi.stubGlobal("window", undefined);
    expect(() => removeLegacyChatSettings()).not.toThrow();
    expect(readPersistedChatSettings(key)).toBeNull();
    vi.unstubAllGlobals();
    expect(storage.getItem("rudix.chat.settings.v1")).toBe("{}");
  });
});
