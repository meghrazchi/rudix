"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FigureTable } from "@/components/admin/insights/FigureTable";
import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { usePeople } from "@/components/admin/insights/use-people";
import { SectionState } from "@/components/ui/SectionState";
import { queryKeys } from "@/lib/api/query";
import { listQuotaChangeLog } from "@/lib/api/quotas";

/** The last changes of the limits. */
export function LimitHistory() {
  const t = useTranslations("adminQuotas.history");
  const { nameOf } = usePeople();
  const log = useQuery({
    queryKey: queryKeys.quotas.changeLog(),
    queryFn: () => listQuotaChangeLog({ limit: 10 }),
  });
  return (
    <SectionState
      isLoading={log.isPending}
      error={log.error}
      onRetry={() => void log.refetch()}
      isEmpty={log.data?.items.length === 0}
      emptyTitle={t("empty")}
    >
      <FigureTable
        label={t("title")}
        rows={log.data?.items ?? []}
        rowId={(entry) => entry.entry_id}
        columns={[
          {
            id: "change",
            header: t("change"),
            cell: (entry) =>
              entry.change_note ??
              t("version", { version: entry.version_number }),
          },
          {
            id: "by",
            header: t("by"),
            cell: (entry) =>
              entry.changed_by_id ? nameOf(entry.changed_by_id) : "-",
          },
          {
            id: "when",
            header: t("when"),
            cell: (entry) => <RelativeDate value={entry.created_at} />,
          },
        ]}
      />
    </SectionState>
  );
}
