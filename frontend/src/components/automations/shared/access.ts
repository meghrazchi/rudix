"use client";

import { denyReason } from "@/lib/navigation/access";
import { navItem } from "@/lib/navigation/definition";
import { useAuthSession } from "@/lib/use-auth-session";
import { useFeatureFlags } from "@/lib/use-feature-flags";

/** The flag is on and this role may have automations. The server decides again. */
export function useMayAutomate(): boolean {
  const { session } = useAuthSession().state;
  const { flags } = useFeatureFlags();
  return (
    flags.automations === true &&
    denyReason(navItem("automations"), session) === null
  );
}
