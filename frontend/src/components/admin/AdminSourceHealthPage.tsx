"use client";

import { useDeferredValue, useMemo, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import type { MenuAction } from "@/components/admin/kit/RowMenu";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { triggerBlobDownload } from "@/components/admin/portability/download";
import { ReviewerForm } from "@/components/admin/source-health/ReviewerForm";
import {
  BAD_STATUSES,
  SOURCE_VALUES,
  useSourceWords,
  type SourceValueGroup,
} from "@/components/admin/source-health/sourceHealthWords";
import { SourceNumbers } from "@/components/admin/source-health/SourceNumbers";
import { SourceProblemDrawer } from "@/components/admin/source-health/SourceProblemDrawer";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import type { TableColumn } from "@/components/ui/table/types";
import {
  useUrlFilters,
  useUrlPage,
  useUrlState,
} from "@/components/ui/use-url-state";
import { updateCollection } from "@/lib/api/collections";
import {
  reindexDocument,
  retryDocumentOcr,
  updateDocumentTrustStatus,
} from "@/lib/api/documents";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import { exportSourceHealth, listSourceHealth } from "@/lib/api/source-health";
import { canViewAdminUsage } from "@/lib/dashboard";
import type {
  SourceHealthQuery,
  SourceHealthRow,
} from "@/lib/schemas/source-health";
import { useAuthSession } from "@/lib/use-auth-session";
import { usePermissions } from "@/lib/use-permissions";

const PAGE_SIZE = 25;
const FILTERS = {
  status: SOURCE_VALUES.statuses,
  freshness: SOURCE_VALUES.freshness,
  source_type: SOURCE_VALUES.sourceTypes,
  review_status: SOURCE_VALUES.review,
  ocr_quality: SOURCE_VALUES.ocr,
  graph_indexed: SOURCE_VALUES.graph,
  missing_metadata: ["true"],
};

const rowKey = (row: SourceHealthRow) => `${row.source_type}-${row.source_id}`;
const rowName = (row: SourceHealthRow) => row.source_name;
const isCollection = (row: SourceHealthRow) => row.source_type === "collection";

type RowJob = "reindex" | "ocr" | "verified" | "deprecated";

async function runJob(row: SourceHealthRow, job: RowJob): Promise<void> {
  if (job === "reindex") await reindexDocument(row.source_id);
  else if (job === "ocr") await retryDocumentOcr(row.source_id);
  else if (isCollection(row)) {
    await updateCollection(row.source_id, {
      review_status: job === "verified" ? "trusted" : "archived",
    });
  } else {
    await updateDocumentTrustStatus(row.source_id, { trust_status: job });
  }
}

export function AdminSourceHealthPage() {
  const { state } = useAuthSession();
  const t = useTranslations("adminSourceHealth");
  if (!canViewAdminUsage(state.session?.role)) {
    return (
      <ForbiddenState
        title={t("access.restrictedTitle")}
        description={t("access.restrictedDescription")}
      />
    );
  }
  return <SourceHealth />;
}

function SourceHealth() {
  const t = useTranslations("adminSourceHealth");
  const word = useSourceWords();
  const { hasPermission } = usePermissions();
  const queryClient = useQueryClient();
  const [search, setSearch] = useUrlState("q", "");
  const [picked, setPicked] = useUrlFilters(FILTERS);
  const [page, setPage] = useUrlPage();
  const [panel, setPanel] = useState<{
    kind: "problem" | "reviewer";
    row: SourceHealthRow;
  } | null>(null);
  const term = useDeferredValue(search.trim());

  const query = {
    page,
    page_size: PAGE_SIZE,
    ...picked,
    ...(picked.missing_metadata ? { missing_metadata: true } : {}),
    ...(term ? { q: term } : {}),
  } as SourceHealthQuery;
  const listQuery = useQuery({
    queryKey: queryKeys.admin.sourceHealthSources(query),
    queryFn: () => listSourceHealth(query),
  });
  const exportMutation = useMutation({
    mutationFn: () => exportSourceHealth(query),
    onSuccess: (blob) => triggerBlobDownload(blob, "source-health.csv"),
  });
  const reload = () => {
    for (const queryKey of [
      queryKeys.admin.sourceHealthSummary,
      queryKeys.admin.sourceHealthCharts,
      ["admin", "source-health", "sources"],
    ]) {
      void queryClient.invalidateQueries({ queryKey });
    }
  };
  const jobMutation = useMutation({
    mutationFn: ({ row, job }: { row: SourceHealthRow; job: RowJob }) =>
      runJob(row, job),
    onSuccess: reload,
  });

  const columns = useMemo<TableColumn<SourceHealthRow>[]>(
    () => [
      {
        id: "name",
        header: t("table.sourceName"),
        cell: (row) => (
          <>
            <Link
              href={
                isCollection(row)
                  ? "/collections"
                  : `/documents/${row.source_id}`
              }
              className="app-focus block rounded break-words hover:underline"
            >
              {row.source_name}
            </Link>
            {row.connector_name ? (
              <span className="text-app-ink-subtle block text-[13px] font-normal">
                {row.connector_name}
              </span>
            ) : null}
          </>
        ),
      },
      {
        id: "type",
        header: t("table.sourceType"),
        cell: (row) => word("sourceTypes", row.source_type),
      },
      {
        id: "status",
        header: t("table.status"),
        cell: (row) => (
          <>
            <StateText
              tone={BAD_STATUSES.includes(row.status) ? "danger" : "neutral"}
              label={word("statuses", row.status)}
            />
            {row.missing_metadata ? (
              <span className="text-app-ink-subtle block text-[13px]">
                {t("badges.missingMetadata")}
              </span>
            ) : null}
          </>
        ),
      },
      {
        id: "freshness",
        header: t("table.freshness"),
        cell: (row) => (
          <StateText
            tone={row.freshness === "fresh" ? "neutral" : "warning"}
            label={word("freshness", row.freshness)}
          />
        ),
      },
      {
        id: "indexed",
        header: t("table.lastIndexed"),
        cell: (row) => <When value={row.last_indexed_at} />,
      },
      {
        id: "updated",
        header: t("table.lastUpdated"),
        cell: (row) => <When value={row.last_updated_at} />,
        defaultHidden: true,
      },
      {
        id: "collection",
        header: t("table.collection"),
        cell: (row) => row.collection_name ?? "-",
        defaultHidden: true,
      },
      {
        id: "owner",
        header: t("table.owner"),
        cell: (row) => row.owner_name ?? "-",
        defaultHidden: true,
      },
      {
        id: "ocr",
        header: t("table.ocrQuality"),
        cell: (row) =>
          row.ocr_quality ? (
            <StateText
              tone={
                ["low", "failed"].includes(row.ocr_quality)
                  ? "warning"
                  : "neutral"
              }
              label={word("ocr", row.ocr_quality)}
            />
          ) : (
            "-"
          ),
        defaultHidden: true,
      },
      {
        id: "review",
        header: t("table.reviewStatus"),
        cell: (row) =>
          row.review_status ? word("review", row.review_status) : "-",
        defaultHidden: true,
      },
    ],
    [t, word],
  );

  function rowActions(row: SourceHealthRow): MenuAction[] {
    const offered = new Set(row.available_actions);
    const mayChange = hasPermission(
      isCollection(row) ? "collections:manage" : "documents:manage",
    );
    const run = (job: RowJob) => () => jobMutation.mutate({ row, job });
    const all: (MenuAction & { name: string; isFree?: boolean })[] = [
      {
        name: "view_error",
        label: t("actions.viewError"),
        onSelect: () => setPanel({ kind: "problem", row }),
        isFree: true,
      },
      {
        name: "reindex",
        label: t("actions.reindex"),
        onSelect: run("reindex"),
      },
      { name: "ocr_retry", label: t("actions.ocrRetry"), onSelect: run("ocr") },
      {
        name: "assign_reviewer",
        label: t("actions.assignReviewer"),
        onSelect: () => setPanel({ kind: "reviewer", row }),
      },
      {
        name: "mark_verified",
        label: t("actions.markVerified"),
        onSelect: run("verified"),
      },
      {
        name: "mark_deprecated",
        label: t("actions.markDeprecated"),
        onSelect: run("deprecated"),
        danger: true,
      },
    ];
    return all
      .filter(({ name, isFree }) => offered.has(name) && (isFree || mayChange))
      .map(({ label, onSelect, danger }) => ({ label, onSelect, danger }));
  }

  const filter = (
    id: keyof typeof FILTERS,
    group: SourceValueGroup,
    label: string,
  ) => ({
    id,
    label: t(label),
    options: SOURCE_VALUES[group].map((value) => ({
      value,
      label: word(group, value),
    })),
    value: picked[id] ?? null,
    onChange: (value: string | null) => {
      setPicked({ [id]: value });
      setPage(1);
    },
  });
  const failure = jobMutation.error ?? exportMutation.error;
  return (
    <TabPage
      description={t("header.description")}
      actions={
        <Button
          onClick={() => exportMutation.mutate()}
          loading={exportMutation.isPending}
        >
          {t("actions.export")}
        </Button>
      }
    >
      <SourceNumbers />
      {failure ? (
        <Notice
          tone="danger"
          onDismiss={() => {
            jobMutation.reset();
            exportMutation.reset();
          }}
        >
          {getApiErrorMessage(failure)}
        </Notice>
      ) : null}
      <AdminTable
        label={t("sources")}
        columns={columns}
        rows={listQuery.data?.rows ?? []}
        rowId={rowKey}
        rowLabel={rowName}
        rowActions={rowActions}
        search={{
          value: search,
          onChange: (value) => {
            setSearch(value);
            setPage(1);
          },
          placeholder: t("filters.searchPlaceholder"),
        }}
        filters={[
          filter("status", "statuses", "filters.status"),
          filter("freshness", "freshness", "filters.freshness"),
        ]}
        moreFilters={[
          filter("source_type", "sourceTypes", "filters.sourceType"),
          filter("review_status", "review", "filters.reviewStatus"),
          filter("ocr_quality", "ocr", "filters.ocrQuality"),
          filter("graph_indexed", "graph", "filters.graphIndexed"),
          {
            ...filter("missing_metadata", "graph", "filters.metadata"),
            options: [{ value: "true", label: t("badges.missingMetadata") }],
          },
        ]}
        paging={{
          kind: "pages",
          page,
          pageSize: PAGE_SIZE,
          total: listQuery.data?.total ?? 0,
          onPageChange: setPage,
        }}
        isLoading={listQuery.isLoading}
        error={listQuery.error}
        onRetry={() => void listQuery.refetch()}
        emptyTitle={t("states.empty")}
        emptyDescription={t("states.emptyHint")}
      />
      {panel?.kind === "problem" ? (
        <SourceProblemDrawer row={panel.row} onClose={() => setPanel(null)} />
      ) : null}
      {panel?.kind === "reviewer" ? (
        <ReviewerForm
          row={panel.row}
          onClose={() => setPanel(null)}
          onSaved={() => {
            setPanel(null);
            reload();
          }}
        />
      ) : null}
    </TabPage>
  );
}
