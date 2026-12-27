"use client";

import { useCallback } from "react";
import { useLocale, useTranslations } from "next-intl";

import { readFrequency } from "@/components/evaluations/schedules/frequency";
import type { SupportedLocale } from "@/i18n/routing";
import type { Schedule } from "@/lib/api/evaluation-runs";

/** Names of the week days in the language of the page; 0 is Sunday. */
export function weekdayName(day: number, locale: SupportedLocale): string {
  // 7 January 2024 was a Sunday.
  return new Intl.DateTimeFormat(locale, {
    weekday: "long",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(2024, 0, 7 + day)));
}

/** Every zone this browser knows, with the one already chosen. */
export function timeZones(current: string): string[] {
  return [...new Set([current, "UTC", ...Intl.supportedValuesOf("timeZone")])];
}

/** "8:00 AM" for "08:00", as the language writes it. */
export function timeText(time: string, locale: SupportedLocale): string {
  return new Intl.DateTimeFormat(locale, {
    timeStyle: "short",
    timeZone: "UTC",
  }).format(new Date(`2024-01-07T${time}:00Z`));
}

/** "Every day at 3:00 AM"; the cron text itself for anything special. */
export function useScheduleText(): (
  schedule: Pick<Schedule, "cron">,
) => string {
  const t = useTranslations("evaluations.schedules.every");
  const locale = useLocale() as SupportedLocale;
  return useCallback(
    ({ cron }) => {
      const { kind, time, weekday } = readFrequency(cron);
      if (kind === "custom") return t("custom", { cron });
      return kind === "daily"
        ? t("daily", { time: timeText(time, locale) })
        : t("weekly", {
            day: weekdayName(weekday, locale),
            time: timeText(time, locale),
          });
    },
    [locale, t],
  );
}
