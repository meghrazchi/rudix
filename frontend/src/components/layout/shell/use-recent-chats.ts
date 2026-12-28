"use client";

import { useEffect, useMemo, useState } from "react";
import {
  useInfiniteQuery,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";

import {
  SESSION_LIST_LIMIT,
  type ChatSessionListInfiniteData,
} from "@/components/chat/chat-types";
import {
  deleteChatSession,
  listChatSessions,
  updateChatSession,
} from "@/lib/api/chat";
import { invalidateAfterMutation, queryKeys } from "@/lib/api/query";

type SessionPage = ChatSessionListInfiniteData["pages"][number];

const SEARCH_DELAY_MS = 300;

/** Chat list of the sidebar: search, paging, rename and delete. */
export function useRecentChats() {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");

  useEffect(() => {
    const timer = window.setTimeout(
      () => setAppliedSearch(search.trim()),
      SEARCH_DELAY_MS,
    );
    return () => window.clearTimeout(timer);
  }, [search]);

  const query = useInfiniteQuery({
    // The unfiltered list is the one the chat page reads titles from.
    queryKey: queryKeys.chat.sessionsQuery(
      appliedSearch ? { search: appliedSearch } : undefined,
    ),
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      listChatSessions({
        limit: SESSION_LIST_LIMIT,
        offset: Number(pageParam),
        search: appliedSearch || undefined,
      }),
    getNextPageParam: (lastPage, allPages) => {
      const loaded = allPages.reduce((sum, page) => sum + page.items.length, 0);
      return loaded < (lastPage.total ?? 0) ? loaded : undefined;
    },
  });

  const sessions = useMemo(() => {
    const byId = new Map(
      (query.data?.pages ?? [])
        .flatMap((page) => page.items)
        .map((session) => [session.session_id, session]),
    );
    return [...byId.values()];
  }, [query.data?.pages]);

  /** Applies a change to every cached list, searched ones included. */
  function updateLists(change: (page: SessionPage) => SessionPage) {
    queryClient.setQueriesData<ChatSessionListInfiniteData>(
      { queryKey: queryKeys.chat.sessions },
      (current) =>
        current?.pages && { ...current, pages: current.pages.map(change) },
    );
  }

  const rename = useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) =>
      updateChatSession(id, { title: title.trim() || null }),
    onSuccess: (updated, { id }) =>
      updateLists((page) => ({
        ...page,
        items: (page.items ?? []).map((session) =>
          session.session_id === id
            ? { ...session, title: updated.title }
            : session,
        ),
      })),
  });

  const remove = useMutation({
    mutationFn: (id: string) => deleteChatSession(id),
    onSuccess: async (_, id) => {
      updateLists((page) => ({
        ...page,
        items: (page.items ?? []).filter(
          (session) => session.session_id !== id,
        ),
        total: Math.max(0, (page.total ?? 0) - 1),
      }));
      await invalidateAfterMutation(queryClient, "chat.session.delete");
    },
  });

  return { query, sessions, search, setSearch, appliedSearch, rename, remove };
}
