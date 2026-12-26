"use client";

import { useSyncExternalStore } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { getMonitoringNotice } from "@/lib/api/ai-security";
import { protectKeys } from "@/lib/api/protect-keys";

const STORAGE_KEY = "rudix.monitoring-notice.v1";
const CHANGED = "rudix:monitoring-notice";

function subscribe(onChange: () => void): () => void {
  window.addEventListener(CHANGED, onChange);
  return () => window.removeEventListener(CHANGED, onChange);
}

function lastRead(): string | null {
  try {
    return window.localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

/**
 * Tells every member that AI activity is monitored for security. It can be
 * closed, and comes back in another organization or when the period changes.
 */
export default function MonitoringNotice({
  organizationId,
}: {
  organizationId: string | null;
}) {
  const t = useTranslations("protect.notice");
  const { data } = useQuery({
    queryKey: protectKeys.notice,
    queryFn: getMonitoringNotice,
    retry: false,
    staleTime: 5 * 60 * 1000,
  });
  const read = useSyncExternalStore(subscribe, lastRead, () => null);
  const version = `${organizationId}:${data?.event_retention_days}`;
  if (!data?.show || read === version) return null;
  return (
    <div
      role="status"
      data-testid="monitoring-notice"
      className="border-app-border bg-app-surface text-app-ink mx-4 mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3 text-sm lg:mx-8"
    >
      <p className="min-w-0">
        {t("text")}{" "}
        {data.event_retention_days === null
          ? null
          : t("kept", { count: data.event_retention_days })}
      </p>
      <button
        type="button"
        className="border-app-border-control text-app-ink rounded-lg border px-3 py-1.5 font-semibold"
        onClick={() => {
          try {
            window.localStorage.setItem(STORAGE_KEY, version);
          } catch {
            // Without storage the notice stays.
          }
          window.dispatchEvent(new Event(CHANGED));
        }}
      >
        {t("understood")}
      </button>
    </div>
  );
}
