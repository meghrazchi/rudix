"use client";

import { useMemo } from "react";
import { useLocale, useTranslations } from "next-intl";

import type { StatusTone } from "@/components/ui/Badge";
import type { PipelineNode, PipelineNodeStatus } from "@/lib/api/pipeline";
import type {
  PipelineExplorerQueryContext,
  PipelineRunType,
} from "@/lib/pipeline-links";

export const STEP_TONE: Record<PipelineNodeStatus, StatusTone> = {
  completed: "success",
  running: "neutral",
  failed: "danger",
  skipped: "neutral",
  pending: "neutral",
};

/** Words of the page: a step or state of a newer server shows as it is. */
export function useStepWords() {
  const t = useTranslations("pipeline");
  return {
    step: (id: string, label: string) =>
      t.has(`steps.${id}`) ? t(`steps.${id}`) : label,
    status: (status: string) =>
      t.has(`statuses.${status}`) ? t(`statuses.${status}`) : status,
  };
}

/** "42 ms" or "3.1 sec" in the language of the page. */
export function useDuration() {
  const locale = useLocale();
  return useMemo(() => {
    const unit = (name: string, digits: number) =>
      new Intl.NumberFormat(locale, {
        style: "unit",
        unit: name,
        unitDisplay: "short",
        maximumFractionDigits: digits,
      });
    const milliseconds = unit("millisecond", 0);
    const seconds = unit("second", 1);
    return (ms: number | null) => {
      if (ms === null) return "-";
      return ms < 1000 ? milliseconds.format(ms) : seconds.format(ms / 1000);
    };
  }, [locale]);
}

/** From the start of the first step to the end of the last one. */
export function totalDuration(steps: readonly PipelineNode[]): number | null {
  const times = (key: "started_at" | "completed_at") =>
    steps.flatMap((step) => (step[key] ? [Date.parse(step[key])] : []));
  const started = times("started_at");
  const completed = times("completed_at");
  if (started.length === 0 || completed.length === 0) return null;
  return Math.max(0, Math.max(...completed) - Math.min(...started));
}

/**
 * What to ask the server for a link. It combines all given ids, and a chat
 * link also carries the document of its first source, so only the most
 * specific id is sent.
 */
export function resolveParams(context: PipelineExplorerQueryContext): {
  run_type: PipelineRunType;
  document_id?: string;
  chat_message_id?: string;
  evaluation_run_id?: string;
} {
  const { runType, evaluationRunId, chatMessageId, documentId } = context;
  if (evaluationRunId) {
    return {
      run_type: runType ?? "evaluation.run",
      evaluation_run_id: evaluationRunId,
    };
  }
  if (chatMessageId) {
    return {
      run_type: runType ?? "chat.answer",
      chat_message_id: chatMessageId,
    };
  }
  return {
    run_type: runType ?? "document.process",
    document_id: documentId ?? undefined,
  };
}
