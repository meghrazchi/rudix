"use client";

import { useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import type { SyncRun } from "@/lib/api/connector-sync";

export type LogEntry = {
  id: number;
  timestamp: string;
  level: "INFO" | "WARN" | "ERROR";
  message: string;
};

const MAX_ENTRIES = 200;
const MAX_ERROR_DETAILS = 5;

function logTime(locale: string, date?: string | null): string {
  return (date ? new Date(date) : new Date()).toLocaleTimeString(locale, {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

/** Collects what changes while a sync runs, one line per change. */
export function useSyncLog(run: SyncRun | undefined): LogEntry[] {
  const t = useTranslations("connectors.detail.log");
  const locale = useLocale();
  const [entries, setEntries] = useState<LogEntry[]>([]);
  const nextId = useRef(0);
  const previous = useRef<SyncRun | undefined>(undefined);

  useEffect(() => {
    const before = previous.current;
    previous.current = run;
    if (!run) return;

    const added: LogEntry[] = [];
    const add = (
      level: LogEntry["level"],
      message: string,
      date?: string | null,
    ) =>
      added.push({
        id: nextId.current++,
        timestamp: logTime(locale, date),
        level,
        message,
      });

    if (run.id !== before?.id) {
      add(
        "INFO",
        t("starting", { trigger: run.trigger_type, version: run.sync_version }),
        run.started_at,
      );
      if (run.items_seen > 0) {
        add("INFO", t("discovered", { count: run.items_seen }));
      }
    } else if (run.status !== before.status) {
      if (run.status === "completed") {
        add(
          "INFO",
          t("complete", {
            upserted: run.items_upserted,
            deleted: run.items_deleted,
          }),
          run.completed_at,
        );
      } else if (run.status === "failed") {
        add("ERROR", run.error_message ?? t("unknownError"));
        Object.entries(run.error_details ?? {})
          .filter(([, v]) => typeof v === "string" || typeof v === "number")
          .slice(0, MAX_ERROR_DETAILS)
          .forEach(([key, value]) => add("ERROR", `  ${key}: ${value}`));
      } else if (run.status === "cancelled") {
        add("WARN", t("cancelled"));
      }
    } else if (run.items_seen !== before.items_seen && run.items_seen > 0) {
      const delta = run.items_seen - Math.max(before.items_seen, 0);
      const indexed = run.items_upserted;
      add(
        "INFO",
        delta > 0
          ? t("scanned", { delta, indexed })
          : t("seen", { seen: run.items_seen, indexed }),
      );
    }

    if (added.length > 0) {
      queueMicrotask(() =>
        setEntries((current) => [...current, ...added].slice(-MAX_ENTRIES)),
      );
    }
  }, [locale, run, t]);

  return entries;
}
