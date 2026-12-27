"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import {
  pauseAutomation,
  resumeAutomation,
  type Automation,
} from "@/lib/api/automations";
import { queryKeys } from "@/lib/api/query";
import { useAuthSession } from "@/lib/use-auth-session";

/** Pauses an automation, or turns it on again. */
export function useToggle() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, status }: Automation) =>
      status === "paused" ? resumeAutomation(id) : pauseAutomation(id),
    onSuccess: () =>
      client.invalidateQueries({ queryKey: queryKeys.automations.list }),
  });
}

/** What an admin paused, only an admin turns on again. */
export function useMayToggle(): (automation: Automation) => boolean {
  const role = useAuthSession().state.session?.role;
  const isAdmin = role === "owner" || role === "admin";
  return ({ status, pause_reason: reason }) =>
    status !== "paused" || reason !== "paused_by_admin" || isAdmin;
}
