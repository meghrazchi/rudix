"use client";

import { useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";

import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { denyReason } from "@/lib/navigation/access";
import { navItem, type NavItemKey } from "@/lib/navigation/definition";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { useAuthSession } from "@/lib/use-auth-session";
import { useEffectivePermissions } from "@/lib/use-permissions";

const TAB_PAGES: Record<string, NavItemKey> = {
  profile: "profile",
  organization: "organizationProfile",
  security: "securityPolicy",
  billing: "billing",
};

/** New address of an old `/settings?tab=` link; other parameters stay. */
export function settingsTarget(
  query: URLSearchParams,
  session: AuthenticatedSession,
  permissions: ReadonlySet<string>,
): string {
  const rest = new URLSearchParams(query);
  rest.delete("tab");
  const item = navItem(
    TAB_PAGES[query.get("tab") ?? "organization"] ?? "profile",
  );
  const page =
    denyReason(item, session, permissions) === null ? item : navItem("profile");
  return rest.size > 0 ? `${page.href}?${rest.toString()}` : page.href;
}

/** `/settings` for one more release: bookmarks, emails and Stripe return here. */
export function SettingsRedirect() {
  const router = useRouter();
  const query = useSearchParams().toString();
  const { session } = useAuthSession().state;
  const { permissions, isLoading } = useEffectivePermissions();

  useEffect(() => {
    if (!session || isLoading) return;
    router.replace(
      settingsTarget(new URLSearchParams(query), session, permissions),
    );
  }, [isLoading, permissions, query, router, session]);

  return (
    <div className="px-4 py-6 lg:px-8">
      <SkeletonBlock rows={4} />
    </div>
  );
}
