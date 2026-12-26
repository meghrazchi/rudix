"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import type { Navigation } from "@/components/layout/shell/use-navigation";
import { listChatSessions } from "@/lib/api/chat";
import { listDocuments, type DocumentStatus } from "@/lib/api/documents";
import { queryKeys } from "@/lib/api/query";

const DOCUMENT_LIMIT = 80;
const CHAT_LIMIT = 40;
const MAX_PER_SECTION = 8;
const DOCUMENT_STATUSES: DocumentStatus[] = [
  "uploaded",
  "processing",
  "indexed",
  "failed",
  "deleting",
  "deleted",
];

function toTokens(value: string): string[] {
  return value.toLowerCase().split(/\s+/).filter(Boolean);
}

function matchesAll(tokens: string[], text: string): boolean {
  const normalized = text.toLowerCase();
  return tokens.every((token) => normalized.includes(token));
}

/** "failed" as the only word also asks the server for failed documents. */
function statusFilter(tokens: string[]): DocumentStatus | undefined {
  if (tokens.length !== 1) return undefined;
  return DOCUMENT_STATUSES.find((status) => status.startsWith(tokens[0]));
}

/** Pages, documents and chats for the command palette. */
export function useCommandSearch(navigation: Navigation, query: string) {
  const tokens = useMemo(() => toTokens(query), [query]);
  const status = statusFilter(tokens);
  const canSee = (key: "documents" | "chat") =>
    navigation.items.some((item) => item.key === key);

  const documentsQuery = useQuery({
    queryKey: queryKeys.documents.list({
      scope: "topbar-command",
      limit: DOCUMENT_LIMIT,
      sort_by: "updated_at",
      sort_order: "desc",
      status: status ?? null,
    }),
    queryFn: () =>
      listDocuments({
        limit: DOCUMENT_LIMIT,
        sort_by: "updated_at",
        sort_order: "desc",
        status,
      }),
    enabled: canSee("documents"),
  });
  const chatsQuery = useQuery({
    queryKey: ["top-bar", "command", "chat-sessions", CHAT_LIMIT],
    queryFn: () => listChatSessions({ limit: CHAT_LIMIT, offset: 0 }),
    enabled: canSee("chat"),
  });

  const pages = navigation
    .search(query, tokens.length === 0 ? "user" : undefined)
    .slice(0, MAX_PER_SECTION);
  const documents = (documentsQuery.data?.items ?? [])
    .filter((item) => matchesAll(tokens, `${item.filename} ${item.status}`))
    .slice(0, MAX_PER_SECTION);
  const chats = (chatsQuery.data?.items ?? [])
    .filter((item) => matchesAll(tokens, item.title ?? ""))
    .slice(0, MAX_PER_SECTION);

  return {
    hasQuery: tokens.length > 0,
    pages,
    documents,
    chats,
    isLoading: documentsQuery.isLoading || chatsQuery.isLoading,
    error: documentsQuery.error ?? chatsQuery.error,
    retry: () => {
      void documentsQuery.refetch();
      void chatsQuery.refetch();
    },
  };
}
