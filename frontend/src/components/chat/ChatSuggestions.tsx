"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { listVerifiedAnswers } from "@/lib/api/verified-answers";

export const MAX_SUGGESTED_QUESTIONS = 4;

/**
 * Questions of the organization's published answers, offered on a new chat.
 * Real questions only: with none published, or while loading, or on an error,
 * nothing is shown.
 */
export function ChatSuggestions({
  organizationId,
  onAsk,
}: {
  organizationId: string | null;
  onAsk: (question: string) => void;
}) {
  const tc = useTranslations("chat.page");
  const { data } = useQuery({
    queryKey: ["verified-answers", "suggested-questions", organizationId],
    queryFn: () =>
      listVerifiedAnswers({
        status: "published",
        limit: MAX_SUGGESTED_QUESTIONS,
      }),
    retry: false,
    staleTime: 5 * 60_000,
  });
  const questions = [
    ...new Set((data?.items ?? []).map((item) => item.question.trim())),
  ]
    .filter(Boolean)
    .slice(0, MAX_SUGGESTED_QUESTIONS);
  if (questions.length === 0) return null;

  return (
    <section
      aria-label={tc("suggestionsLabel")}
      className="mx-auto w-full max-w-[720px] px-4 pt-4 lg:px-0"
    >
      <h3 className="text-app-ink-muted px-3 text-sm">
        {tc("suggestionsLabel")}
      </h3>
      <ul className="mt-1">
        {questions.map((question) => (
          <li key={question}>
            <button
              type="button"
              dir="auto"
              onClick={() => onAsk(question)}
              className="app-focus text-app-ink hover:bg-app-subtle line-clamp-2 w-full rounded-lg px-3 py-2 text-start text-sm"
            >
              {question}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
