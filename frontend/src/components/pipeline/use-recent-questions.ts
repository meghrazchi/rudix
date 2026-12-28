"use client";

import { useQuery } from "@tanstack/react-query";

import { listChatSessionMessages, listChatSessions } from "@/lib/api/chat";
import { queryKeys } from "@/lib/api/query";

export type RecentQuestion = {
  /** Message id of the answer. */
  id: string;
  question: string;
  askedAt: string;
};

const CHATS = 8;
const MESSAGES = 20;

/** The last questions of the person in their own chats, newest first. */
export async function loadRecentQuestions(): Promise<RecentQuestion[]> {
  const chats = await listChatSessions({ limit: CHATS });
  const pages = await Promise.all(
    chats.items.map((chat) =>
      listChatSessionMessages(chat.session_id, {
        limit: MESSAGES,
        order: "desc",
      }),
    ),
  );
  return pages
    .flatMap(({ items }) =>
      items.flatMap((answer, index) => {
        // Newest first: the question comes right after its answer.
        const question = items[index + 1];
        return answer.role === "assistant" && question?.role === "user"
          ? [
              {
                id: answer.message_id,
                question: question.content,
                askedAt: question.created_at,
              },
            ]
          : [];
      }),
    )
    .sort((a, b) => b.askedAt.localeCompare(a.askedAt));
}

export function useRecentQuestions() {
  return useQuery({
    queryKey: [...queryKeys.chat.sessions, "recent-questions"],
    queryFn: loadRecentQuestions,
  });
}
