"use client";

import { useCallback } from "react";
import { useTranslations } from "next-intl";

import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";

/** Reasons of the server that these pages can say in words. */
const KNOWN = [
  "cost_limit_unpriced_model",
  "requires_run_engine_v2",
  "executor_not_allowed",
  "cancel_not_supported",
  "retry_not_supported",
  "run_not_finished",
  "nothing_to_retry",
  "interval_too_short",
  "invalid_cron",
  "invalid_timezone",
  "schedule_limit_reached",
  "idempotency_key_reused",
  "dataset_not_published",
  "dataset_snapshot_unavailable",
] as const;

/** Text of a failed action, or null without one. */
export function useErrorText(): (error: unknown) => string | null {
  const t = useTranslations("evaluations.errors");
  return useCallback(
    (error: unknown) => {
      if (!error) return null;
      const code = isApiClientError(error)
        ? KNOWN.find((known) => known === (error.code as string))
        : undefined;
      return code ? t(code) : getApiErrorMessage(error);
    },
    [t],
  );
}
