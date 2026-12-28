"use client";

import { useMutation } from "@tanstack/react-query";

import {
  errorDetail,
  hasCode,
} from "@/components/automations/shared/use-error-text";
import { useRun } from "@/components/automations/shared/use-run";
import { runAutomation } from "@/lib/api/automations";

/** Starts a run and follows it; one that already works is followed instead. */
export function useRunNow(automationId: string) {
  const start = useMutation({
    mutationFn: async () => {
      try {
        return (await runAutomation(automationId)).id;
      } catch (error) {
        const active = errorDetail(error, "run_id");
        if (hasCode(error, "run_active") && typeof active === "string") {
          return active;
        }
        throw error;
      }
    },
  });
  const run = useRun(start.data ?? null);
  const error = start.error ?? run.error;
  return {
    start: () => start.mutate(),
    error,
    isBusy:
      !error && (start.isPending || (start.data !== undefined && !run.ended)),
    ended: run.ended ? run.data : undefined,
  };
}
