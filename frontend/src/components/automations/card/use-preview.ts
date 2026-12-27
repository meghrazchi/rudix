"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";

import {
  previewKey,
  toSettings,
  type CardForm,
} from "@/components/automations/card/card-schema";
import { useRun } from "@/components/automations/shared/use-run";
import { getAutomationResult, previewAutomation } from "@/lib/api/automations";
import { queryKeys } from "@/lib/api/query";

/** Asks for a real result of the card and waits for it. */
export function usePreview() {
  const [asked, setAsked] = useState<string | null>(null);
  const start = useMutation({
    mutationFn: (form: CardForm) =>
      previewAutomation({
        recipe_key: form.recipe,
        settings: toSettings(form),
        answer_language: form.language,
      }),
  });
  const runId = start.data?.id ?? null;
  const run = useRun(runId);
  const resultId = run.data?.result_id ?? null;
  const result = useQuery({
    queryKey: queryKeys.automations.result(resultId ?? ""),
    queryFn: () => getAutomationResult(String(resultId)),
    enabled: resultId !== null,
  });
  const outcome = run.data?.outcome ?? null;
  const isQuiet = run.ended && resultId === null && outcome === "nothing_new";
  const isReady = result.data !== undefined || isQuiet;
  const error = start.error ?? run.error ?? result.error;
  return {
    /** The values the preview belongs to. */
    key: asked,
    runId,
    result: result.data,
    isReady,
    error,
    /** It ended without anything to show. */
    hasFailed: run.ended && resultId === null && !isQuiet,
    outcome,
    isBusy:
      start.isPending ||
      (runId !== null &&
        !error &&
        (resultId === null ? !run.ended : result.isLoading)),
    /** The model is busy; the server tries again on its own. */
    isSlow: Boolean(run.data?.retry_at) && !run.ended,
    show: (form: CardForm) => {
      setAsked(previewKey(form));
      start.mutate(form);
    },
  };
}

export type Preview = ReturnType<typeof usePreview>;
