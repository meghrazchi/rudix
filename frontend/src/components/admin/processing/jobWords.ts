"use client";

import { useCallback } from "react";
import { useTranslations } from "next-intl";

import type { StateTone } from "@/components/admin/kit/StateText";
import { wordFor } from "@/components/admin/kit/words";

export const JOB_WORDS = {
  jobTypes: [
    "extraction",
    "reindex",
    "deletion_cleanup",
    "evaluation",
    "connector_sync",
    "connector_sync_schedule",
    "dead_letter",
  ],
  statuses: ["failed", "retrying", "resolved", "cancelled"],
  auditActions: ["retry", "cancel", "mark_resolved"],
} as const;

/** Names of background jobs and their states. */
export function useJobWords() {
  const t = useTranslations("adminFailedJobs");
  return useCallback(
    (group: keyof typeof JOB_WORDS, value: string) =>
      wordFor(JOB_WORDS[group], value, (known) => t(`${group}.${known}`)),
    [t],
  );
}

export const jobTone = (status: string): StateTone =>
  status === "failed" ? "danger" : "neutral";
