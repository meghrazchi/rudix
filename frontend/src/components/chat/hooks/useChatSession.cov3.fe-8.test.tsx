import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useChatSession } from "@/components/chat/hooks/useChatSession";
import {
  deleteChatSession,
  listChatSessionMessages,
  listChatSessions,
  updateChatSession,
  type ChatSessionMessageResponse,
} from "@/lib/api/chat";
import { listSessionFeedback } from "@/lib/api/feedback";

vi.mock("@/lib/api/chat", () => ({
  createChatSession: vi.fn(),
  deleteChatSession: vi.fn(),
  listChatSessionMessages: vi.fn(),
  listChatSessions: vi.fn(),
  updateChatSession: vi.fn(),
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
  const searchParams = new URLSearchParams(options.search ?? "");
  const view = renderHook(
    () =>
      useChatSession({
        searchParams,
        chatFeedbackEnabled: options.feedback ?? false,
        setFeedbackByMessageId,
        setQuestion,
      }),
    { wrapper },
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
    expect(result.current.totalSessions).toBe(2);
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

  it("closes the row menu on outside clicks only", async () => {
    const { result } = renderSession();
    const menu = document.createElement("div");
    const inside = document.createElement("button");
    menu.appendChild(inside);
    document.body.appendChild(menu);
    result.current.sessionMenuRef.current = menu as HTMLDivElement;

    act(() => result.current.setOpenSessionMenuId("s-1"));
    act(() => {
      inside.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    });
    expect(result.current.openSessionMenuId).toBe("s-1");

    act(() => {
      document.body.dispatchEvent(
        new MouseEvent("mousedown", { bubbles: true }),
      );
    });
    expect(result.current.openSessionMenuId).toBeNull();
    menu.remove();
  });

  it("finds the delete candidate and closes the dialog with Escape", async () => {
    const { result } = renderSession();
    await waitFor(() => expect(result.current.sessions).toHaveLength(2));

    // The overlay only listens once its container exists.
    result.current.deleteSessionModalRef.current =
      document.createElement("div");
    act(() => result.current.handleDeleteRequest("missing"));
    expect(result.current.deleteSessionCandidate).toBeNull();
    act(() => result.current.handleDeleteRequest("s-2"));
    expect(result.current.deleteSessionCandidate?.session_id).toBe("s-2");

    act(() => {
      document.dispatchEvent(
        new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
      );
    });
    await waitFor(() =>
      expect(result.current.deleteSessionCandidate).toBeNull(),
    );

    act(() => result.current.handleDeleteRequest("s-1"));
    act(() => result.current.handleDeleteCancel());
    expect(result.current.deleteSessionCandidate).toBeNull();
    expect(deleteChatSession).not.toHaveBeenCalled();
  });
});

describe("useChatSession rename", () => {
  it("prefills an empty title, cancels, and saves a blank title as null", async () => {
    vi.mocked(updateChatSession).mockResolvedValue({
      session_id: "s-1",
    } as unknown as Awaited<ReturnType<typeof updateChatSession>>);
    const { result } = renderSession();
    await waitFor(() => expect(result.current.sessions).toHaveLength(2));

    act(() => result.current.handleRenameRequest("s-2", null));
    expect(result.current.editingSessionId).toBe("s-2");
    expect(result.current.editingSessionTitle).toBe("");
    act(() => result.current.handleRenameCancel());
    expect(result.current.editingSessionId).toBeNull();

    act(() => result.current.handleRenameRequest("s-1", "First"));
    act(() => result.current.setEditingSessionTitle("   "));
    act(() => result.current.handleRenameSave("s-1"));
    await waitFor(() => expect(result.current.editingSessionId).toBeNull());
    expect(updateChatSession).toHaveBeenCalledWith("s-1", { title: null });
    await waitFor(() =>
      expect(result.current.sessions.map((s) => s.title)).toEqual([null, null]),
    );
  });

  it("writes the saved title into the searched list and skips empty caches", async () => {
    vi.mocked(updateChatSession).mockResolvedValue({
      session_id: "s-1",
      title: "Renamed",
    } as unknown as Awaited<ReturnType<typeof updateChatSession>>);
    const { result, client } = renderSession();
    await waitFor(() => expect(result.current.sessions).toHaveLength(2));

    act(() => result.current.setSessionSearchQuery("  Fir "));
    await waitFor(() =>
      expect(result.current.debouncedSearchQuery).toBe("Fir"),
    );
    await waitFor(() =>
      expect(listChatSessions).toHaveBeenCalledWith(
        expect.objectContaining({ search: "Fir" }),
      ),
    );
    await waitFor(() => expect(result.current.sessions).toHaveLength(2));
    // A cached query under the sessions key that never received data.
    client
      .getQueryCache()
      .build(client, { queryKey: ["chat", "sessions", "empty"] });

    act(() => result.current.handleRenameRequest("s-1", "First"));
    act(() => result.current.setEditingSessionTitle(" Renamed "));
    act(() => result.current.handleRenameSave("s-1"));

    await waitFor(() =>
      expect(result.current.sessions[0].title).toBe("Renamed"),
    );
    expect(result.current.sessions[1].title).toBeNull();
    expect(updateChatSession).toHaveBeenCalledWith("s-1", {
      title: "Renamed",
    });
  });
});

describe("useChatSession delete", () => {
  it("resets the composer when the active session is deleted", async () => {
    vi.mocked(deleteChatSession).mockResolvedValue(
      undefined as unknown as Awaited<ReturnType<typeof deleteChatSession>>,
    );
    window.history.replaceState(null, "", "/chat?session_id=s-1");
    const { result, setQuestion } = renderSession({ search: "session_id=s-1" });
    await waitFor(() => expect(result.current.thread).toHaveLength(1));
    await waitFor(() => expect(result.current.sessions).toHaveLength(2));

    // After deletion the server no longer returns the session.
    vi.mocked(listChatSessions).mockResolvedValue(
      listResult([item("s-2", null)], 1),
    );
    act(() => result.current.handleDeleteConfirm("s-1"));

    await waitFor(() => expect(result.current.activeSessionId).toBeNull());
    await waitFor(() =>
      expect(result.current.sessions.map((s) => s.session_id)).toEqual(["s-2"]),
    );
    expect(result.current.totalSessions).toBe(1);
    expect(result.current.thread).toEqual([]);
    expect(setQuestion).toHaveBeenCalledWith("");
    expect(window.location.search).toBe("");
  });

  it("keeps the active session and tolerates pages without a total", async () => {
    vi.mocked(deleteChatSession).mockResolvedValue(
      undefined as unknown as Awaited<ReturnType<typeof deleteChatSession>>,
    );
    vi.mocked(listChatSessions).mockResolvedValue(
      listResult([item("s-1", "First"), item("s-2", null)], null),
    );
    const { result, client, setQuestion } = renderSession();
    await waitFor(() => expect(result.current.sessions).toHaveLength(2));
    act(() => result.current.setSessionSearchQuery("x"));
    await waitFor(() => expect(result.current.debouncedSearchQuery).toBe("x"));
    await waitFor(() => expect(result.current.sessions).toHaveLength(2));
    client
      .getQueryCache()
      .build(client, { queryKey: ["chat", "sessions", "empty"] });

    vi.mocked(listChatSessions).mockResolvedValue(
      listResult([item("s-1", "First")], null),
    );
    act(() => result.current.handleDeleteConfirm("s-2"));

    await waitFor(() =>
      expect(result.current.sessions.map((s) => s.session_id)).toEqual(["s-1"]),
    );
    expect(deleteChatSession).toHaveBeenCalledWith("s-2");
    expect(setQuestion).not.toHaveBeenCalled();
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
