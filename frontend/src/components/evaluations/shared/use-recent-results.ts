"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import {
  resultsBySet,
  type SetResult,
} from "@/components/evaluations/shared/recent-results";
import { listRuns, type RunList } from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";
import { isActiveRun } from "@/lib/evaluations/run-format";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";

const RECENT = { limit: 200, offset: 0 };

/** Polls a list of runs only while one of them is working, never after an error. */
export function useRunListInterval() {
  return useRealtimeAwareInterval(
    (query: { state: { status: string; data?: RunList } }) =>
      query.state.status !== "error" &&
      query.state.data?.items.some((run) => isActiveRun(run.status))
        ? 5_000
        : false,
    { covered: false },
  );
}

/**
 * Last result and change of every set, read from one list of the most recent
 * runs. `complete` is false when older runs were left out: a set without a
 * result may then have one that is not in the list.
 */
export function useRecentResults() {
  const interval = useRunListInterval();
  const query = useQuery({
    queryKey: queryKeys.evaluations.runs(RECENT),
    queryFn: () => listRuns(RECENT),
    refetchInterval: interval,
  });
  const results = useMemo<Map<string, SetResult>>(
    () => resultsBySet(query.data?.items ?? []),
    [query.data],
  );
  return {
    query,
    results,
    complete: (query.data?.total ?? 0) <= (query.data?.items.length ?? 0),
  };
}
