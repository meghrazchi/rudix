import type { ReactNode } from "react";

import { PageContainer } from "@/components/templates/PageContainer";
import { PageHeader, type PageHeaderProps } from "@/components/ui/PageHeader";

export type ListTemplateProps = PageHeaderProps & {
  /** Optional one-line notice or a few numbers above the table. */
  summary?: ReactNode;
  /** The DataTable (or Tabs of tables). */
  children: ReactNode;
  /** The Drawer with the opened row, and dialogs. */
  overlay?: ReactNode;
};

/** Title, one primary action, table, drawer. */
export function ListTemplate({
  summary,
  children,
  overlay,
  ...header
}: ListTemplateProps) {
  return (
    <PageContainer>
      <PageHeader {...header} />
      {summary}
      {children}
      {overlay}
    </PageContainer>
  );
}
