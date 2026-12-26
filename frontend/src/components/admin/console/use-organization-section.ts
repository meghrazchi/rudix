"use client";

import { useMemo } from "react";

import { isAdminLikeRole } from "@/components/settings/organization/orgSettingsShared";
import { getOrganizationCapabilities } from "@/lib/api/organization";
import { useAuthSession } from "@/lib/use-auth-session";

/** Props the former organization settings sections share. */
export function useOrganizationSection() {
  const { session } = useAuthSession().state;
  const role = session?.role ?? null;
  const capabilities = useMemo(() => getOrganizationCapabilities(), []);
  return {
    capabilities,
    session,
    isAdmin: isAdminLikeRole(role),
    isOwner: role === "owner",
  };
}
