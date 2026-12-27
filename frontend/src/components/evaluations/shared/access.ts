"use client";

import { useAuthSession } from "@/lib/use-auth-session";

/**
 * What the buttons show. Owners and admins check, publish, delete and plan;
 * members also edit questions; everyone else reads. The server decides again.
 */
export function useEvaluationAccess(): {
  canManage: boolean;
  canEdit: boolean;
} {
  const role = useAuthSession().state.session?.role;
  const canManage = role === "owner" || role === "admin";
  return { canManage, canEdit: canManage || role === "member" };
}
