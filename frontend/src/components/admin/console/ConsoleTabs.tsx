"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { PageHeader } from "@/components/ui/PageHeader";
import { Tabs } from "@/components/ui/Tabs";
import { useTabParam } from "@/components/ui/use-tab-param";
import type { NavItemKey } from "@/lib/navigation/definition";

export type ConsoleTab = {
  /** Value of `?tab=`; its label is the message `nav.tabs.<page>.<id>`. */
  id: string;
  content: ReactNode;
  /** Period, export or main button of this tab, at the top right. */
  actions?: ReactNode;
};

/**
 * Admin page made of tabs: name and purpose from the navigation messages, one
 * tab per former page. The tab content is not mounted until it is opened.
 */
export function ConsoleTabs({
  page,
  tabs,
}: {
  page: NavItemKey;
  tabs: readonly ConsoleTab[];
}) {
  const t = useTranslations("nav");
  const title = t(`items.${page}.label`);
  const [active] = useTabParam(tabs.map((tab) => tab.id));
  return (
    <div className="mx-auto w-full max-w-[1400px] pt-6">
      <div className="px-4 pb-2 lg:px-8">
        <PageHeader
          title={title}
          description={t(`items.${page}.description`)}
          actions={tabs.find((tab) => tab.id === active)?.actions}
        />
      </div>
      <Tabs
        fullBleed
        label={title}
        tabs={tabs.map((tab) => ({
          ...tab,
          label: t(`tabs.${page}.${tab.id}`),
        }))}
      />
    </div>
  );
}
