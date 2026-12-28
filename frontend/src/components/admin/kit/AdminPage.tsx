"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { PageContainer } from "@/components/templates/PageContainer";
import { PageHeader } from "@/components/ui/PageHeader";
import type { NavItemKey } from "@/lib/navigation/definition";

/** Admin page without tabs: name and purpose come from the navigation. */
export function AdminPage({
  page,
  actions,
  width,
  children,
}: {
  page: NavItemKey;
  /** One primary button. */
  actions?: ReactNode;
  width?: "wide" | "narrow";
  children: ReactNode;
}) {
  const t = useTranslations("nav");
  return (
    <PageContainer width={width}>
      <PageHeader
        title={t(`items.${page}.label`)}
        description={t(`items.${page}.description`)}
        actions={actions}
      />
      {children}
    </PageContainer>
  );
}

/** Content of one tab in `ConsoleTabs`: a line of help and the main action. */
export function TabPage({
  description,
  actions,
  narrow = false,
  children,
}: {
  description?: ReactNode;
  actions?: ReactNode;
  narrow?: boolean;
  children: ReactNode;
}) {
  return (
    <div
      className={`w-full space-y-6 px-4 py-6 lg:px-8 ${narrow ? "max-w-[880px]" : ""}`}
    >
      {description || actions ? (
        <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
          <p className="text-app-ink-muted max-w-2xl text-sm">{description}</p>
          <div className="flex flex-wrap items-center gap-2 empty:hidden">
            {actions}
          </div>
        </div>
      ) : null}
      {children}
    </div>
  );
}
