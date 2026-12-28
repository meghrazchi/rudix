"use client";

import { useMemo } from "react";
import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";

import type { AuthenticatedSession } from "@/lib/auth-session";
import {
  findNavItem,
  groupNavItems,
  visibleNavItems,
  type NavGroupEntry,
} from "@/lib/navigation/access";
import type {
  NavGroup,
  NavItem,
  NavItemKey,
} from "@/lib/navigation/definition";
import { useFeatureFlags } from "@/lib/use-feature-flags";

export type Navigation = {
  /** Page of the current address; null for an unknown one. */
  active: NavItem | null;
  /** Every page this person can open, in definition order. */
  items: NavItem[];
  userGroups: NavGroupEntry[];
  adminGroups: NavGroupEntry[];
  /** Sees at least one page of the admin console. */
  hasAdminConsole: boolean;
  label: (key: NavItemKey) => string;
  description: (key: NavItemKey) => string;
  groupLabel: (group: NavGroup) => string;
  /** Search over label, purpose, synonyms and group name. */
  search: (query: string, area?: "user" | "admin") => NavItem[];
};

export function useNavigation(
  session: AuthenticatedSession,
  permissions?: ReadonlySet<string> | null,
): Navigation {
  const t = useTranslations("nav");
  const pathname = usePathname();
  const { flags } = useFeatureFlags();

  return useMemo(() => {
    const items = visibleNavItems({ session, permissions, flags });
    const label = (key: NavItemKey) => t(`items.${key}.label`);
    const description = (key: NavItemKey) => t(`items.${key}.description`);
    const groupLabel = (group: NavGroup) => t(`groups.${group}`);
    return {
      active: findNavItem(pathname),
      items,
      userGroups: groupNavItems(items, "user"),
      adminGroups: groupNavItems(items, "admin"),
      hasAdminConsole: items.some((item) => item.key === "adminOverview"),
      label,
      description,
      groupLabel,
      search: (query, area) => {
        const tokens = query.toLowerCase().split(/\s+/).filter(Boolean);
        return items.filter((item) => {
          if (area && item.area !== area) return false;
          const text = [
            label(item.key),
            description(item.key),
            t(`items.${item.key}.synonyms`),
            groupLabel(item.group),
          ]
            .join(" ")
            .toLowerCase();
          return tokens.every((token) => text.includes(token));
        });
      },
    };
  }, [flags, pathname, permissions, session, t]);
}
