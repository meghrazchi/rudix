"use client";

import type { ReactNode } from "react";
import clsx from "clsx";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";

import {
  PeriodSelect,
  usePeriod,
} from "@/components/admin/insights/PeriodSelect";
import { LoadingState } from "@/components/states/LoadingState";
import { PageContainer } from "@/components/templates/PageContainer";
import { PageHeader } from "@/components/ui/PageHeader";
import { getVisibleReportSections } from "@/lib/reports";
import { useAuthSession } from "@/lib/use-auth-session";

/** Heading, period and the reports a role may open. */
export function ReportsShell({ children }: { children: ReactNode }) {
  const t = useTranslations("reports");
  const nav = useTranslations("nav.items.reports");
  const pathname = usePathname();
  const [period, setPeriod] = usePeriod();
  const { session } = useAuthSession().state;
  if (!session) {
    return (
      <PageContainer>
        <LoadingState title={t("loading")} />
      </PageContainer>
    );
  }
  const sections = getVisibleReportSections(session.role);
  return (
    <PageContainer>
      <PageHeader
        title={nav("label")}
        description={nav("description")}
        actions={
          sections.length > 1 ? (
            <PeriodSelect value={period} onChange={setPeriod} />
          ) : null
        }
      />
      {sections.length > 1 ? (
        <nav
          aria-label={t("sectionsLabel")}
          className="hide-scrollbar border-app-border flex gap-6 overflow-x-auto border-b"
        >
          {sections.map(({ id, href }) => (
            <Link
              key={id}
              href={period === "30d" ? href : `${href}?period=${period}`}
              aria-current={pathname === href ? "page" : undefined}
              className={clsx(
                "app-focus -mb-px shrink-0 rounded-t border-b-2 py-2.5 text-sm font-medium whitespace-nowrap transition-colors",
                pathname === href
                  ? "border-app-accent text-app-accent"
                  : "text-app-ink-muted hover:text-app-ink border-transparent",
              )}
            >
              {t(`sections.${id}`)}
            </Link>
          ))}
        </nav>
      ) : null}
      {children}
    </PageContainer>
  );
}
