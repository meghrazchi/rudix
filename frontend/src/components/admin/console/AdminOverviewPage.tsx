"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import { useNavigation } from "@/components/layout/shell/use-navigation";
import { NavIcon } from "@/components/layout/shell/NavIcon";
import { PageContainer } from "@/components/templates/PageContainer";
import { PageHeader } from "@/components/ui/PageHeader";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { useAuthSession } from "@/lib/use-auth-session";
import { useEffectivePermissions } from "@/lib/use-permissions";

/**
 * Start of the admin console: the pages this person can open, by task. UI-04
 * puts the dashboard (attention, numbers, charts) above this list.
 */
export function AdminOverviewPage() {
  const { session } = useAuthSession().state;
  return session ? <AdminPageList session={session} /> : null;
}

function AdminPageList({ session }: { session: AuthenticatedSession }) {
  const t = useTranslations("nav");
  const { permissions } = useEffectivePermissions();
  const navigation = useNavigation(session, permissions);
  return (
    <PageContainer>
      <PageHeader
        title={navigation.label("adminOverview")}
        description={t("shell.overview.description")}
      />
      <div className="grid gap-x-10 gap-y-8 md:grid-cols-2 xl:grid-cols-3">
        {navigation.adminGroups.map(({ group, items }) => (
          <section key={group} aria-labelledby={`admin-group-${group}`}>
            <h2
              id={`admin-group-${group}`}
              className="text-app-ink mb-2 flex items-center gap-2 text-base font-semibold"
            >
              <NavIcon
                name={
                  items[0].icon === "connectors" ? "sources" : items[0].icon
                }
              />
              {navigation.groupLabel(group)}
            </h2>
            <ul className="border-app-border border-t">
              {items.map((item) => (
                <li key={item.key} className="border-app-border border-b">
                  <Link
                    href={item.href}
                    className="app-focus hover:bg-app-subtle block rounded px-1 py-2.5 text-sm"
                  >
                    <span className="text-app-ink block font-medium">
                      {navigation.label(item.key)}
                    </span>
                    <span className="text-app-ink-subtle block text-[13px]">
                      {navigation.description(item.key)}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </PageContainer>
  );
}
