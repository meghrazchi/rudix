"use client";

import { useCallback, useMemo } from "react";
import { useTranslations } from "next-intl";

import { AdminLinks } from "@/components/admin/overview/AdminLinks";
import { AttentionList } from "@/components/admin/overview/AttentionList";
import { OverviewDashboard } from "@/components/admin/overview/OverviewDashboard";
import { useNavigation } from "@/components/layout/shell/use-navigation";
import { DashboardTemplate } from "@/components/templates/DashboardTemplate";
import type { AuthenticatedSession } from "@/lib/auth-session";
import type { NavItemKey } from "@/lib/navigation/definition";
import { useAuthSession } from "@/lib/use-auth-session";
import { useEffectivePermissions } from "@/lib/use-permissions";

/** Start of the admin console: what to act on, the figures, all pages. */
export function AdminOverviewPage() {
  const { session } = useAuthSession().state;
  return session ? <Overview session={session} /> : null;
}

function Overview({ session }: { session: AuthenticatedSession }) {
  const t = useTranslations("adminOverview");
  const { permissions } = useEffectivePermissions();
  const navigation = useNavigation(session, permissions);
  const openable = useMemo(
    () => new Set(navigation.items.map((item) => item.key)),
    [navigation.items],
  );
  const canOpen = useCallback(
    (page: NavItemKey) => openable.has(page),
    [openable],
  );
  const title = navigation.label("adminOverview");
  const attention = <AttentionList canOpen={canOpen} />;
  const links = <AdminLinks navigation={navigation} />;

  // The figures belong to pages that only owners and admins can open.
  return canOpen("usage") ? (
    <OverviewDashboard
      title={title}
      description={t("description")}
      attention={attention}
      links={links}
    />
  ) : (
    <DashboardTemplate
      title={title}
      description={navigation.description("adminOverview")}
      attention={attention}
    >
      {links}
    </DashboardTemplate>
  );
}
