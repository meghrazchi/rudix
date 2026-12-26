"use client";

import { useQuery } from "@tanstack/react-query";

import { getStatusBanner } from "@/lib/api/incidents";
import { queryKeys } from "@/lib/api/query";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";
import { useAuthSession } from "@/lib/use-auth-session";

const SEVERITY_COLORS: Record<string, string> = {
  critical: "bg-app-danger text-app-on-accent",
  high: "bg-app-warning text-app-on-accent",
  medium: "bg-app-warning text-app-on-accent",
  low: "bg-app-accent text-app-on-accent",
};

export function ServiceStatusBanner() {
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
    ? "bg-app-ink-subtle text-app-on-accent"
    : (SEVERITY_COLORS[severity] ?? SEVERITY_COLORS.medium);

  const label = isMaintenance ? "Maintenance" : "Incident";
  const message =
    banner.banner_message ??
    (isMaintenance
      ? "Scheduled maintenance is in progress."
      : "We are investigating a service issue.");

  return (
    <div
      role="status"
      aria-live="polite"
      className={`flex items-center justify-center gap-2 px-4 py-2 text-xs font-semibold ${colorClass}`}
    >
      <span className="rounded bg-white/20 px-1.5 py-0.5 text-[10px] font-semibold tracking-wide uppercase">
        {label}
      </span>
      <span>{message}</span>
    </div>
  );
}
