"use client";

import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";

import {
  SOURCE_TONE,
  SourceMark,
  sourceStatus,
} from "@/components/connectors/source-status";
import { RelativeDate } from "@/components/documents/RelativeDate";
import { StatusText } from "@/components/documents/StatusText";
import { ListTemplate } from "@/components/templates";
import { Button, DataTable, type TableColumn } from "@/components/ui";
import type { ConnectorConnectionSummary } from "@/lib/api/connectors";
import { denyReason } from "@/lib/navigation/access";
import { navItem } from "@/lib/navigation/definition";
import { availableSourcesQuery } from "@/lib/queries/available-sources";
import { useAuthSession } from "@/lib/use-auth-session";

type Source = ConnectorConnectionSummary;

/** Every source this person may ask in. Management lives in the admin console. */
export function ConnectedSourcesPage() {
  const t = useTranslations("nav");
  const format = useFormatter();
  const query = useQuery(availableSourcesQuery);
  const { session } = useAuthSession().state;
  const canManage = denyReason(navItem("manageConnectors"), session) === null;

  const columns: TableColumn<Source>[] = [
    {
      id: "name",
      header: t("shell.sources.column.name"),
      cell: (source) => (
        <span className="flex items-center gap-2.5 font-medium">
          <SourceMark name={source.provider.display_name} />
          {source.display_name}
        </span>
      ),
      sortValue: (source) => source.display_name,
    },
    {
      id: "status",
      header: t("shell.sources.column.status"),
      cell: (source) => {
        const status = sourceStatus(source);
        return (
          <StatusText
            tone={SOURCE_TONE[status]}
            label={t(`shell.sources.status.${status}`)}
          />
        );
      },
      sortValue: sourceStatus,
    },
    {
      id: "documents",
      header: t("shell.sources.column.documents"),
      cell: (source) => format.number(source.indexed_document_count),
      sortValue: (source) => source.indexed_document_count,
      align: "end",
    },
    {
      id: "lastSync",
      header: t("shell.sources.column.lastSync"),
      cell: (source) =>
        source.last_sync_at ? (
          <RelativeDate value={source.last_sync_at} />
        ) : (
          t("shell.sources.neverSynced")
        ),
      sortValue: (source) => source.last_sync_at,
    },
    {
      id: "ask",
      header: t("shell.sources.column.action"),
      cell: (source) => (
        <Button
          size="sm"
          href={`/chat?connection_id=${encodeURIComponent(source.id)}`}
        >
          {t("shell.sources.askAction")}
        </Button>
      ),
    },
  ];

  return (
    <ListTemplate
      title={t("items.connectors.label")}
      description={t("items.connectors.description")}
      actions={
        canManage ? (
          <>
            <Button href="/admin/sources/connectors">
              {t("shell.sources.manage")}
            </Button>
            <Button
              variant="primary"
              href="/admin/sources/connectors#catalog"
              icon={<Plus aria-hidden="true" className="h-4 w-4" />}
            >
              {t("shell.sources.add")}
            </Button>
          </>
        ) : undefined
      }
    >
      <DataTable
        label={t("shell.sources.label")}
        columns={columns}
        rows={query.data?.items ?? []}
        rowId={(source) => source.id}
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("shell.sources.empty")}
        emptyDescription={t("shell.sources.emptyHint")}
      />
    </ListTemplate>
  );
}
