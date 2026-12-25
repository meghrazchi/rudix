"use client";

import { useQueryClient } from "@tanstack/react-query";

import { queryKeys } from "@/lib/api/query";
import type { IncidentSeverity, IncidentStatus } from "@/lib/api/incidents";

export const INCIDENT_STATUSES: readonly IncidentStatus[] = [
  "investigating",
  "identified",
  "monitoring",
  "resolved",
];
export const INCIDENT_SEVERITIES: readonly IncidentSeverity[] = [
  "critical",
  "high",
  "medium",
  "low",
];

/** "chat, search" as a list. */
export function toServices(text: string): string[] {
  return text
    .split(",")
    .map((service) => service.trim())
    .filter(Boolean);
}

/** Loads everything again that shows incidents. */
export function useRefreshIncidents(): () => void {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({
      queryKey: queryKeys.admin.incidents(),
    });
    void queryClient.invalidateQueries({
      queryKey: queryKeys.admin.statusSnapshot,
    });
  };
}
