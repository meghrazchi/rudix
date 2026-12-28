"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { getStatusBanner } from "@/lib/api/incidents";
import { queryKeys } from "@/lib/api/query";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";
import { useAuthSession } from "@/lib/use-auth-session";

/** Soft backgrounds with normal text; the word before it says what it is. */
const SEVERITY_CLASS: Record<string, string> = {
  critical: "bg-app-danger-soft",
  high: "bg-app-warning-soft",
  medium: "bg-app-warning-soft",
  low: "bg-app-subtle",
};

export function ServiceStatusBanner() {
  const t = useTranslations("appShell.serviceStatus");
  const { state } = useAuthSession();
  const isAuthenticated = state.status === "authenticated";

  // Incidents and maintenance windows publish `incident` events (R07-07).
  const bannerInterval = useRealtimeAwareInterval(120_000);
  const bannerQuery = useQuery({
    queryKey: queryKeys.statusBanner,
    queryFn: getStatusBanner,
    enabled: isAuthenticated,
    refetchInterval: bannerInterval,
    refetchIntervalInBackground: false,
    staleTime: 60_000,
  });

  const banner = bannerQuery.data;
  if (!banner) return null;
  if (!banner.has_active_incident && !banner.has_active_maintenance)
    return null;

  const isMaintenance = banner.has_active_maintenance;
  const severity = banner.highest_severity ?? "medium";
  const colorClass = isMaintenance
    ? "bg-app-subtle"
    : (SEVERITY_CLASS[severity] ?? SEVERITY_CLASS.medium);
  const kind = isMaintenance ? "maintenance" : "incident";

  return (
    <div
      role="status"
      className={`text-app-ink border-app-border flex flex-wrap items-center justify-center gap-x-2 border-b px-4 py-2 text-sm ${colorClass}`}
    >
      <span className="font-semibold">{t(kind)}</span>
      <span>{banner.banner_message ?? t(`${kind}Text`)}</span>
    </div>
  );
}
