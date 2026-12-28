"use client";

import { useCallback } from "react";
import { useLocale, useTranslations } from "next-intl";

import type { SupportedLocale } from "@/i18n/routing";
import { formatDateTime } from "@/lib/i18n-format";

/** Name of a check: its own, otherwise when it was started. */
export function useRunTitle(): (run: {
  run_name?: string | null;
  created_at: string;
}) => string {
  const t = useTranslations("evaluations.runs");
  const locale = useLocale() as SupportedLocale;
  return useCallback(
    (run) =>
      run.run_name ||
      t("untitled", { date: formatDateTime(run.created_at, locale) }),
    [locale, t],
  );
}
