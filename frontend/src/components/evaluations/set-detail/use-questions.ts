"use client";

import { useQuery } from "@tanstack/react-query";

import {
  listEvaluationQuestions,
  type EvaluationQuestionResponse,
} from "@/lib/api/evaluations";
import { queryKeys } from "@/lib/api/query";

const PAGE = 200;

/** Every question of a set: search and filters then cover all of them. */
export async function loadQuestions(
  setId: string,
): Promise<EvaluationQuestionResponse[]> {
  const items: EvaluationQuestionResponse[] = [];
  for (;;) {
    const page = await listEvaluationQuestions(setId, {
      limit: PAGE,
      offset: items.length,
    });
    items.push(...page.items);
    if (page.items.length === 0 || items.length >= page.total) return items;
  }
}

export function useQuestions(setId: string) {
  return useQuery({
    queryKey: queryKeys.evaluations.setQuestions(setId),
    queryFn: () => loadQuestions(setId),
  });
}
