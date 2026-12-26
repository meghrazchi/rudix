"use client";

import { useTranslations } from "next-intl";

import { intervalMinutes } from "@/components/connectors/detail/connection-format";
import type { SyncJob } from "@/lib/api/connector-sync";

const HOUR = 60;
const DAY = 24 * HOUR;
const WEEK = 7 * DAY;

/** "Every hour", "Every 90 minutes", "Every week". */
export function useIntervalLabel(): (minutes: number) => string {
  const t = useTranslations("connectors.detail.schedule");
  return (minutes) => {
    if (minutes === WEEK) return t("everyWeek");
    if (minutes % DAY === 0) return t("everyDays", { count: minutes / DAY });
    if (minutes % HOUR === 0) return t("everyHours", { count: minutes / HOUR });
    return t("everyMinutes", { count: minutes });
  };
}

export function useFrequencyLabel(): (job: SyncJob) => string {
  const t = useTranslations("connectors.detail.schedule");
  const intervalLabel = useIntervalLabel();
  return (job) =>
    job.schedule.type === "interval"
      ? intervalLabel(intervalMinutes(job))
      : t("manualOnly");
}
