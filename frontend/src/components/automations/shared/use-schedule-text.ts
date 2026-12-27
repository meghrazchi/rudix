"use client";

import { useCallback } from "react";
import { useLocale, useTranslations } from "next-intl";

import { browserZone } from "@/components/automations/shared/recipes";
import {
  timeText,
  weekdayName,
} from "@/components/evaluations/schedules/use-schedule-text";
import type { SupportedLocale } from "@/i18n/routing";
import type { Automation, AutomationSchedule } from "@/lib/api/automations";

export const WEEKDAYS = [
  "monday",
  "tuesday",
  "wednesday",
  "thursday",
  "friday",
  "saturday",
  "sunday",
] as const;

/** Name of a week day in the language of the page. */
export const dayName = (day: string, locale: SupportedLocale): string =>
  weekdayName(WEEKDAYS.findIndex((known) => known === day) + 1, locale);

/** "Every Monday at 8:00 AM", with the zone when it is not the reader's. */
export function useScheduleText(): (schedule: AutomationSchedule) => string {
  const t = useTranslations("automations.when");
  const locale = useLocale() as SupportedLocale;
  return useCallback(
    (schedule) => {
      const { kind, at_most: atMost, timezone } = schedule;
      if (kind === "manual") return t("manual");
      if (kind === "on_change") return t(`on_change.${atMost}`);
      const when = t(kind, {
        time: timeText(schedule.time, locale),
        day: dayName(schedule.weekday ?? "monday", locale),
        date: String(schedule.day ?? 1),
      });
      return timezone === browserZone()
        ? when
        : t("zone", { when, zone: timezone });
    },
    [locale, t],
  );
}

/** Day and time of a planned result, in the reader's own time. */
export function useMomentText(): (value: string) => string {
  const locale = useLocale() as SupportedLocale;
  return useCallback(
    (value) =>
      new Intl.DateTimeFormat(locale, {
        weekday: "long",
        day: "numeric",
        month: "long",
        hour: "numeric",
        minute: "2-digit",
      }).format(new Date(value)),
    [locale],
  );
}

/** When the next result comes. */
export function useNextText(): (
  automation: Pick<Automation, "status" | "schedule" | "next_run_at">,
) => string {
  const t = useTranslations("automations.next");
  const moment = useMomentText();
  return useCallback(
    ({ status, schedule, next_run_at: next }) => {
      if (status === "paused") return t("paused");
      // The time of an "on change" automation is only a safety check.
      if (schedule.kind === "on_change") return t("on_change");
      return next ? moment(next) : t("manual");
    },
    [moment, t],
  );
}
