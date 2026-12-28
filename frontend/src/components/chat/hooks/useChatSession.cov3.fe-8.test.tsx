import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useChatSession } from "@/components/chat/hooks/useChatSession";
import {
  listChatSessionMessages,
  listChatSessions,
  type ChatSessionMessageResponse,
} from "@/lib/api/chat";
import { listSessionFeedback } from "@/lib/api/feedback";

vi.mock("@/lib/api/chat", () => ({
  createChatSession: vi.fn(),
  listChatSessionMessages: vi.fn(),
  listChatSessions: vi.fn(),
}));

vi.mock("@/lib/api/feedback", () => ({
  listSessionFeedback: vi.fn(),
}));

function item(id: string, title: string | null) {
  return {
    session_id: id,
    title,
    created_at: "2026-05-14T10:00:00Z",
    updated_at: "2026-05-14T10:00:00Z",
    message_count: 0,
  };
}

type ListResult = Awaited<ReturnType<typeof listChatSessions>>;

function listResult(items: ReturnType<typeof item>[], total: number | null) {
  return { items, total, limit: 10, offset: 0 } as unknown as ListResult;
}

function message(id: string, role: "user" | "assistant", minute: number) {
  return {
    message_id: id,
    role,
    content: `${role}-${id}`,
    confidence_score: role === "assistant" ? 0.9 : null,
    confidence_category: role === "assistant" ? "high" : null,
    citations: [],
    created_at: new Date(Date.UTC(2026, 4, 14, 10, minute)).toISOString(),
  } as unknown as ChatSessionMessageResponse;
}

function renderSession(options: { search?: string; feedback?: boolean } = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const setFeedbackByMessageId = vi.fn();
  const setQuestion = vi.fn();
  const view = renderHook(
    (searchParams: URLSearchParams) =>
      useChatSession({
        searchParams,
        chatFeedbackEnabled: options.feedback ?? false,
        setFeedbackByMessageId,
        setQuestion,
      }),
    { wrapper, initialProps: new URLSearchParams(options.search ?? "") },
  );
  return { ...view, client, setFeedbackByMessageId, setQuestion };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(listChatSessions).mockResolvedValue(
    listResult([item("s-1", "First"), item("s-2", null)], 2),
  );
  vi.mocked(listChatSessionMessages).mockResolvedValue({
    items: [message("a1", "assistant", 1), message("u1", "user", 0)],
    total: null,
    limit: 100,
    offset: 0,
    next_cursor: null,
  });
  vi.mocked(listSessionFeedback).mockResolvedValue({
    items: [],
  } as unknown as Awaited<ReturnType<typeof listSessionFeedback>>);
});

describe("useChatSession session list", () => {
  it("de-duplicates sessions repeated across pages and stops at the total", async () => {
    vi.mocked(listChatSessions).mockResolvedValue(
      listResult([item("s-1", "First"), item("s-1", "First")], 2),
    );
    const { result } = renderSession();
    await waitFor(() => expect(result.current.sessions).toHaveLength(1));
    expect(result.current.sessionsQuery.hasNextPage).toBe(false);
  });

  it("treats a missing total as the end of the list", async () => {
    vi.mocked(listChatSessions).mockResolvedValue(
      listResult([item("s-1", "First")], null),
    );
    const { result } = renderSession();
    await waitFor(() => expect(result.current.sessions).toHaveLength(1));
    expect(result.current.sessionsQuery.hasNextPage).toBe(false);
  });

  it("asks for the next page after the loaded ones", async () => {
    vi.mocked(listChatSessions).mockResolvedValue(
      listResult([item("s-1", "First")], 5),
    );
    const { result } = renderSession();
    await waitFor(() =>
      expect(result.current.sessionsQuery.hasNextPage).toBe(true),
    );
  });
});

describe("useChatSession and the address", () => {
  it("starts over when the sidebar leaves the chat", async () => {
    const { result, rerender, setQuestion } = renderSession({
      search: "session_id=s-1",
    });
    await waitFor(() => expect(result.current.thread).toHaveLength(1));
    expect(setQuestion).not.toHaveBeenCalled();

    rerender(new URLSearchParams());

    expect(result.current.activeSessionId).toBeNull();
    expect(result.current.thread).toEqual([]);
    expect(setQuestion).toHaveBeenCalledWith("");
  });

  it("clears the chat and its address for a new chat", async () => {
    window.history.replaceState(null, "", "/chat?session_id=s-1");
    const { result, setQuestion } = renderSession({ search: "session_id=s-1" });
    await waitFor(() => expect(result.current.thread).toHaveLength(1));
    act(() => result.current.resetForNewChat());
    expect(result.current.activeSessionId).toBeNull();
    expect(setQuestion).toHaveBeenCalledWith("");
    expect(window.location.search).toBe("");
  });

  it("opens another chat and drops the pending question", async () => {
    const { result, rerender } = renderSession({ search: "session_id=s-1" });
    act(() => result.current.setPendingQuestion("still waiting"));
    rerender(new URLSearchParams("session_id=s-2"));
    expect(result.current.activeSessionId).toBe("s-2");
    expect(result.current.pendingQuestion).toBeNull();
  });

  it("keeps the pending question when sending it put the id in the address", () => {
    const { result, rerender } = renderSession();
    act(() => {
      result.current.setActiveSessionId("s-9");
      result.current.setPendingQuestion("first question");
    });
    rerender(new URLSearchParams("session_id=s-9"));
    expect(result.current.activeSessionId).toBe("s-9");
    expect(result.current.pendingQuestion).toBe("first question");
  });
});

describe("useChatSession history hydration", () => {
  it("merges stored feedback for the opened session", async () => {
    vi.mocked(listSessionFeedback).mockResolvedValue({
      items: [{ message_id: "a1", rating: "up" }],
    } as unknown as Awaited<ReturnType<typeof listSessionFeedback>>);
    const { result, setFeedbackByMessageId } = renderSession({
      search: "session_id=s-1",
      feedback: true,
    });
    await waitFor(() =>
      expect(setFeedbackByMessageId).toHaveBeenCalledTimes(1),
    );
    const update = setFeedbackByMessageId.mock.calls[0][0] as (
      previous: Record<string, unknown>,
    ) => Record<string, unknown>;
    expect(update({ old: 1 })).toEqual({
      old: 1,
      a1: { message_id: "a1", rating: "up" },
    });
    expect(result.current.thread).toHaveLength(1);
  });

  it("keeps the history when feedback cannot be loaded", async () => {
    vi.mocked(listSessionFeedback).mockRejectedValue(new Error("down"));
    const { result, setFeedbackByMessageId } = renderSession({
      search: "session_id=s-1",
      feedback: true,
    });
    await waitFor(() => expect(result.current.thread).toHaveLength(1));
    await waitFor(() =>
      expect(result.current.sessionMessagesQuery.isSuccess).toBe(true),
    );
    expect(setFeedbackByMessageId).not.toHaveBeenCalled();
  });

  it("does not overwrite turns that arrived while history was loading", async () => {
    let resolve: (value: unknown) => void = () => {};
    vi.mocked(listChatSessionMessages).mockReturnValue(
      new Promise((done) => {
        resolve = done as (value: unknown) => void;
      }) as ReturnType<typeof listChatSessionMessages>,
    );
    const { result } = renderSession({ search: "session_id=s-1" });
    await waitFor(() => expect(listChatSessionMessages).toHaveBeenCalled());

    const liveTurn = {
      question: "live",
      response: { message_id: "live-1", citations: [] },
    } as unknown as (typeof result.current.thread)[number];
    act(() => result.current.setThreadsBySession({ "s-1": [liveTurn] }));
    await act(async () => {
      resolve({
        items: [message("a1", "assistant", 1), message("u1", "user", 0)],
        next_cursor: null,
      });
    });

    expect(result.current.thread.map((t) => t.response.message_id)).toEqual([
      "live-1",
    ]);
    // A selected id outside the thread falls back to the latest turn.
    act(() => result.current.setSelectedResponseMessageId("other"));
    expect(result.current.selectedCitationTurn?.question).toBe("live");
    await waitFor(() =>
      expect(result.current.activeSessionDisplayTitle).toBe("First"),
    );
  });

  it("returns the raw response when refetched without an active session", async () => {
    const { result } = renderSession();
    await act(async () => {
      await result.current.sessionMessagesQuery.refetch();
    });
    expect(listChatSessionMessages).toHaveBeenCalledWith("", {
      limit: 100,
      order: "desc",
    });
    expect(result.current.threadsBySession).toEqual({});
  });
});
