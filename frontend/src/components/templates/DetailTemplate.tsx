import type { ReactNode } from "react";

import { PageContainer } from "@/components/templates/PageContainer";
import { PageHeader, type PageHeaderProps } from "@/components/ui/PageHeader";
import { Tabs, type TabItem } from "@/components/ui/Tabs";

export type DetailTemplateProps<T extends string> = PageHeaderProps & {
  /** Key facts in one row under the title. */
  facts?: readonly { label: string; value: ReactNode }[];
  tabs?: readonly TabItem<T>[];
  /** Accessible name of the tabs; the title is used when left out. */
  tabsLabel?: string;
  /** Result of an action or a warning, above the facts. */
  notice?: ReactNode;
  children?: ReactNode;
};

/** One thing: status and actions in the header, sub-areas as tabs. */
export function DetailTemplate<T extends string = string>({
  facts,
  tabs,
  tabsLabel,
  notice,
  children,
  ...header
}: DetailTemplateProps<T>) {
  return (
    <PageContainer>
      <PageHeader {...header} />
      {notice}
      {facts ? (
        <dl className="flex flex-wrap gap-x-10 gap-y-4 text-sm">
          {facts.map((fact) => (
            <div key={fact.label}>
              <dt className="text-app-ink-subtle">{fact.label}</dt>
              <dd className="text-app-ink mt-0.5">{fact.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {tabs ? <Tabs label={tabsLabel ?? header.title} tabs={tabs} /> : null}
      {children}
    </PageContainer>
  );
}
