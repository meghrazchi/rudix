import { Children, type ReactNode } from "react";

import { PageContainer } from "@/components/templates/PageContainer";
import { PageHeader, type PageHeaderProps } from "@/components/ui/PageHeader";

export type DashboardTemplateProps = PageHeaderProps & {
  /** What needs action now. Leave it out when there is nothing. */
  attention?: ReactNode;
  /** At most five StatTile elements. */
  stats?: ReactNode;
  /** At most four ChartFrame elements, two per row on wide screens. */
  charts?: ReactNode;
  /** Lists and shortcuts below the charts. */
  children?: ReactNode;
};

const STAT_COLUMNS: Record<number, string> = {
  1: "xl:grid-cols-1",
  2: "xl:grid-cols-2",
  3: "xl:grid-cols-3",
  4: "xl:grid-cols-4",
};

/** Attention, key numbers, charts, then lists: in this order on every dashboard. */
export function DashboardTemplate({
  attention,
  stats,
  charts,
  children,
  ...header
}: DashboardTemplateProps) {
  const statCount = Children.toArray(stats).length;
  return (
    <PageContainer>
      <PageHeader {...header} />
      {attention}
      {stats ? (
        <div
          className={`grid grid-cols-1 gap-4 min-[420px]:grid-cols-2 lg:grid-cols-3 ${STAT_COLUMNS[statCount] ?? "xl:grid-cols-5"}`}
        >
          {stats}
        </div>
      ) : null}
      {charts ? (
        <div className="grid gap-4 lg:grid-cols-2">{charts}</div>
      ) : null}
      {children}
    </PageContainer>
  );
}
