"use client";

import { useQuery } from "@tanstack/react-query";

import {
  listEvaluationSets,
  type EvaluationSetListResponse,
} from "@/lib/api/evaluations";
import { queryKeys } from "@/lib/api/query";

const PAGE = 200;

/** Every set of the organization: the server has no search and no single read. */
export async function loadQuestionSets(): Promise<EvaluationSetListResponse> {
  const first = await listEvaluationSets({ limit: PAGE, offset: 0 });
  const items = [...first.items];
  while (items.length < first.total) {
    const next = await listEvaluationSets({
      limit: PAGE,
      offset: items.length,
    });
    if (next.items.length === 0) break;
    items.push(...next.items);
  }
  return { ...first, items };
}

export function useQuestionSets(enabled = true) {
  return useQuery({
    queryKey: queryKeys.evaluations.sets,
    queryFn: loadQuestionSets,
    enabled,
  });
}
