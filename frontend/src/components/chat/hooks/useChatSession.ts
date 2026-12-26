import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";

import { useInfiniteQuery, useMutation, useQuery } from "@tanstack/react-query";

import { buildHistoryPage } from "@/components/chat/chat-history";
import { useChatHistoryPages } from "@/components/chat/hooks/useChatHistoryPages";
import {
  CHAT_HISTORY_PAGE_SIZE,
  SESSION_LIST_LIMIT,
  type ChatTurn,
} from "@/components/chat/chat-types";
import {
  activeThreadKey,
  toSessionDisplayTitle,
} from "@/components/chat/chat-turns";
import { replaceSessionParamInUrl } from "@/components/chat/chat-session-utils";
import {
  createChatSession,
  listChatSessionMessages,
  listChatSessions,
} from "@/lib/api/chat";
import {
  listSessionFeedback,
  type MessageFeedbackResponse,
} from "@/lib/api/feedback";
import { queryKeys } from "@/lib/api/query";

export function useChatSession({
  searchParams,
  chatFeedbackEnabled,
  setFeedbackByMessageId,
  setQuestion,
}: {
  searchParams: URLSearchParams;
  chatFeedbackEnabled: boolean;
  setFeedbackByMessageId: Dispatch<
    SetStateAction<Record<string, MessageFeedbackResponse>>
  >;
  setQuestion: Dispatch<SetStateAction<string>>;
}) {
  const lastAppliedSessionIdRef = useRef<string | null>(null);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [threadsBySession, setThreadsBySession] = useState<
    Record<string, ChatTurn[]>
  >({});
  const [selectedResponseMessageId, setSelectedResponseMessageId] = useState<
    string | null
  >(null);
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);
  const [submitRequestId, setSubmitRequestId] = useState<string | null>(null);
  const sessionsQuery = useInfiniteQuery({
    // Same list as the sidebar, so titles and renames stay in step.
    queryKey: queryKeys.chat.sessionsQuery(undefined),
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      listChatSessions({
        limit: SESSION_LIST_LIMIT,
        offset: Number(pageParam),
      }),
    getNextPageParam: (lastPage, allPages) => {
      const loadedCount = allPages.reduce(
        (total, page) => total + page.items.length,
        0,
      );
      if (loadedCount >= (lastPage.total ?? 0)) {
        return undefined;
      }
      return loadedCount;
    },
  });

  const sessions = useMemo(() => {
    const allItems =
      sessionsQuery.data?.pages.flatMap((page) => page.items) ?? [];
    const seen = new Set<string>();
    return allItems.filter((session) => {
      if (seen.has(session.session_id)) {
        return false;
      }
      seen.add(session.session_id);
      return true;
    });
  }, [sessionsQuery.data?.pages]);

  const shouldLoadActiveSessionHistory =
    activeSessionId !== null &&
    (threadsBySession[activeThreadKey(activeSessionId)] ?? []).length === 0;

  const resetForNewChat = useCallback(() => {
    setActiveSessionId(null);
    setSelectedResponseMessageId(null);
    setQuestion("");
    setPendingQuestion(null);
    setSubmitRequestId(null);
    replaceSessionParamInUrl(null);
  }, [setQuestion]);

  useEffect(() => {
    const sessionIdFromQuery = searchParams.get("session_id");
    if (!sessionIdFromQuery) {
      if (lastAppliedSessionIdRef.current) {
        // The sidebar left this chat: "New chat", a source, or a deleted chat.
        lastAppliedSessionIdRef.current = null;
        setActiveSessionId(null);
        setSelectedResponseMessageId(null);
        setPendingQuestion(null);
        setSubmitRequestId(null);
        setQuestion("");
      }
      return;
    }
    if (lastAppliedSessionIdRef.current === sessionIdFromQuery) {
      return;
    }
    lastAppliedSessionIdRef.current = sessionIdFromQuery;
    // Sending the first question puts the id of the open chat in the address:
    // the question that is still pending must stay then.
    const isOpen = sessionIdFromQuery === activeSessionId;
    setActiveSessionId(sessionIdFromQuery);
    setPendingQuestion((pending) => (isOpen ? pending : null));
    setSubmitRequestId((requestId) => (isOpen ? requestId : null));
  }, [activeSessionId, searchParams, setQuestion]);

  const history = useChatHistoryPages({ activeSessionId, setThreadsBySession });
  const { recordHistoryPage } = history;

  // Newest page first (R05-11); older pages load from the top of the thread.
  const sessionMessagesQuery = useQuery({
    queryKey: queryKeys.chat.sessionMessages(activeSessionId ?? ""),
    queryFn: async () => {
      const response = await listChatSessionMessages(activeSessionId ?? "", {
        limit: CHAT_HISTORY_PAGE_SIZE,
        order: "desc",
      });
      if (!activeSessionId) {
        return response;
      }
      const threadKey = activeThreadKey(activeSessionId);
      const { turns: hydratedTurns, state: pageState } = buildHistoryPage(
        response.items,
        response.next_cursor,
      );
      setThreadsBySession((previous) => {
        const existing = previous[threadKey];
        if (existing && existing.length > 0) {
          return previous;
        }
        return {
          ...previous,
          [threadKey]: hydratedTurns,
        };
      });
      // The query only runs while this thread is empty, so the cursor matches.
      recordHistoryPage(activeSessionId, pageState);
      if (chatFeedbackEnabled) {
        try {
          const feedbackResponse = await listSessionFeedback(activeSessionId);
          setFeedbackByMessageId((previous) => {
            const next = { ...previous };
            for (const fb of feedbackResponse.items) {
              next[fb.message_id] = fb;
            }
            return next;
          });
        } catch {
          // non-critical — feedback state remains as-is
        }
      }
      return response;
    },
    enabled: shouldLoadActiveSessionHistory,
  });

  const activeSession =
    sessions.find((item) => item.session_id === activeSessionId) ?? null;
  const thread = useMemo(
    () => threadsBySession[activeThreadKey(activeSessionId)] ?? [],
    [activeSessionId, threadsBySession],
  );
  const activeSessionDisplayTitle = useMemo(() => {
    if (!activeSessionId) {
      return null;
    }
    return toSessionDisplayTitle(activeSession?.title, thread);
  }, [activeSession?.title, activeSessionId, thread]);
  const effectiveSelectedResponseMessageId = useMemo(() => {
    if (thread.length === 0) {
      return null;
    }
    if (
      selectedResponseMessageId &&
      thread.some(
        (turn) => turn.response.message_id === selectedResponseMessageId,
      )
    ) {
      return selectedResponseMessageId;
    }
    return thread[thread.length - 1].response.message_id;
  }, [selectedResponseMessageId, thread]);
  const selectedCitationTurn =
    thread.find(
      (turn) => turn.response.message_id === effectiveSelectedResponseMessageId,
    ) ??
    thread[thread.length - 1] ??
    null;

  const createSessionMutation = useMutation({
    mutationFn: (title: string | null) => createChatSession({ title }),
  });

  return {
    activeSessionId,
    setActiveSessionId,
    threadsBySession,
    setThreadsBySession,
    selectedResponseMessageId,
    setSelectedResponseMessageId,
    pendingQuestion,
    setPendingQuestion,
    submitRequestId,
    setSubmitRequestId,
    sessionsQuery,
    sessions,
    sessionMessagesQuery,
    hasOlderMessages: history.hasOlderMessages,
    isLoadingOlder: history.isLoadingOlder,
    olderMessagesError: history.olderMessagesError,
    loadOlderMessages: history.loadOlderMessages,
    activeSession,
    thread,
    activeSessionDisplayTitle,
    selectedCitationTurn,
    createSessionMutation,
    resetForNewChat,
  };
}

export type ChatSessionController = ReturnType<typeof useChatSession>;
