"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { AdminTable } from "@/components/admin/kit/AdminTable";
import { When } from "@/components/admin/kit/When";
import type { TableColumn } from "@/components/ui/table/types";
import { useUrlPage } from "@/components/ui/use-url-state";
import {
  listModelProviderChangeLog,
  type ModelProviderChangeLogEntry,
} from "@/lib/api/model-provider-settings";
import { queryKeys } from "@/lib/api/query";

const PAGE_SIZE = 10;
const entryId = (entry: ModelProviderChangeLogEntry) => entry.entry_id;

/** Who changed the models before, and why. */
export function ModelChanges() {
  const t = useTranslations("adminModelProvider");
  const [page, setPage] = useUrlPage();
  const params = { limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE };
  const query = useQuery({
    queryKey: queryKeys.modelProviderSettings.changeLog(params),
    queryFn: () => listModelProviderChangeLog(params),
  });
  const columns = useMemo<TableColumn<ModelProviderChangeLogEntry>[]>(
    () => [
      {
        id: "change",
        header: t("history.change"),
        cell: (entry) => entry.change_note || t("history.noNote"),
      },
      {
        id: "model",
        header: t("fields.llmModel"),
        cell: (entry) =>
          typeof entry.settings_snapshot.llm_model === "string" ? (
            <bdi dir="ltr">{entry.settings_snapshot.llm_model}</bdi>
          ) : (
            "-"
          ),
      },
      {
        id: "when",
        header: t("history.when"),
        cell: (entry) => <When value={entry.created_at} />,
      },
      {
        id: "version",
        header: t("history.version"),
        cell: (entry) => entry.version_number,
        align: "end",
      },
      {
        id: "person",
        header: t("history.person"),
        cell: (entry) => entry.changed_by_id ?? "-",
        defaultHidden: true,
      },
    ],
    [t],
  );
  return (
    <AdminTable
      label={t("history.title")}
      columns={columns}
      rows={query.data?.items ?? []}
      rowId={entryId}
      rowLabel={entryId}
      paging={{
        kind: "pages",
        page,
        pageSize: PAGE_SIZE,
        total: query.data?.total ?? 0,
        onPageChange: setPage,
      }}
      isLoading={query.isLoading}
      error={query.error}
      onRetry={() => void query.refetch()}
      emptyTitle={t("history.empty")}
    />
  );
}
