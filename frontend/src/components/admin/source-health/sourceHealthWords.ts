"use client";

import { useCallback } from "react";
import { useTranslations } from "next-intl";

import { wordFor } from "@/components/admin/kit/words";

/** Values the server knows, in the order of the filters. */
export const SOURCE_VALUES = {
  sourceTypes: ["file", "connector", "collection"],
  statuses: [
    "indexed",
    "uploaded",
    "processing",
    "pending_scan",
    "failed",
    "extraction_failed",
    "infected",
    "quarantined",
    "blocked",
    "ocr_applied",
    "skipped",
    "unsupported",
    "delete_requested",
    "deleting",
    "retained_by_policy",
    "healthy",
    "degraded",
    "pending",
    "archived",
  ],
  freshness: ["fresh", "stale", "expired"],
  ocr: ["high", "medium", "low", "failed", "not_required"],
  review: [
    "current",
    "trusted",
    "needs_review",
    "stale",
    "expired",
    "archived",
  ],
  graph: ["yes", "no", "failed"],
} as const;

export type SourceValueGroup = keyof typeof SOURCE_VALUES;

export const BAD_STATUSES: readonly string[] = [
  "failed",
  "extraction_failed",
  "infected",
  "quarantined",
  "blocked",
  "degraded",
];

/** States of a source in words. */
export function useSourceWords() {
  const t = useTranslations("adminSourceHealth");
  return useCallback(
    (group: SourceValueGroup, value: string) =>
      wordFor(SOURCE_VALUES[group], value, (known) => t(`${group}.${known}`)),
    [t],
  );
}
