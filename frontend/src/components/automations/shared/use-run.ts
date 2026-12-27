"use client";

import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { getAutomationRun, type AutomationRun } from "@/lib/api/automations";
import { queryKeys } from "@/lib/api/query";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";

const POLL_MS = 2_000;

export const isLive = (run: Pick<AutomationRun, "status"> | undefined) =>
  run === undefined || run.status === "queued" || run.status === "running";

/**
 * Follows a run somebody waits for. It asks also while live updates work: an
 * event that got lost must not leave the person waiting.
 */
export function useRun(runId: string | null) {
  const client = useQueryClient();
  const interval = useRealtimeAwareInterval(
    (query: { state: { data?: AutomationRun } }) =>
      isLive(query.state.data) ? POLL_MS : false,
    { covered: false },
  );
  const run = useQuery({
    queryKey: queryKeys.automations.run(runId ?? ""),
    queryFn: () => getAutomationRun(String(runId)),
    enabled: runId !== null,
    refetchInterval: interval,
  });
  const ended = run.data !== undefined && !isLive(run.data);
  useEffect(() => {
    if (!ended) return;
    void client.invalidateQueries({ queryKey: queryKeys.automations.list });
    void client.invalidateQueries({
      queryKey: queryKeys.automations.results(),
    });
  }, [client, ended]);
  return { ...run, ended };
}
