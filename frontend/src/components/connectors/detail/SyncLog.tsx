"use client";

import { useEffect, useRef } from "react";
import { Download } from "lucide-react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import type { LogEntry } from "@/components/connectors/detail/use-sync-log";
import { IconButton } from "@/components/ui/IconButton";

const LEVEL_CLASS: Record<LogEntry["level"], string> = {
  INFO: "text-app-ink-subtle",
  WARN: "text-app-warning",
  ERROR: "text-app-danger",
};

function downloadLog(entries: LogEntry[]) {
  const text = entries
    .map((entry) => `[${entry.timestamp}] ${entry.level}: ${entry.message}`)
    .join("\n");
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "sync-log.txt";
  link.click();
  URL.revokeObjectURL(url);
}

/** What happened in the sync that ran while this page was open. */
export function SyncLog({
  entries,
  isActive,
}: {
  entries: LogEntry[];
  isActive: boolean;
}) {
  const t = useTranslations("connectors.detail.log");
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const box = boxRef.current;
    if (box) box.scrollTop = box.scrollHeight;
  }, [entries]);

  if (entries.length === 0) return null;

  return (
    <section aria-labelledby="sync-log-title">
      <div className="mb-2 flex items-center justify-between gap-3">
        <h2
          id="sync-log-title"
          className="text-app-ink text-base font-semibold"
        >
          {t("title")}
        </h2>
        <IconButton
          size="sm"
          label={t("download")}
          icon={<Download aria-hidden="true" className="h-4 w-4" />}
          onClick={() => downloadLog(entries)}
        />
      </div>
      <div
        ref={boxRef}
        role="log"
        tabIndex={0}
        aria-labelledby="sync-log-title"
        className="app-focus border-app-border text-app-ink max-h-64 space-y-1 overflow-y-auto rounded-lg border p-4 font-mono text-xs leading-5"
      >
        {entries.map((entry) => (
          <p key={entry.id} className="break-words">
            <span className="text-app-ink-subtle">{entry.timestamp}</span>{" "}
            <span className={clsx(LEVEL_CLASS[entry.level])}>
              {entry.level}
            </span>{" "}
            <bdi>{entry.message}</bdi>
          </p>
        ))}
        {isActive ? (
          <p className="text-app-ink-subtle">{t("processing")}</p>
        ) : null}
      </div>
    </section>
  );
}
