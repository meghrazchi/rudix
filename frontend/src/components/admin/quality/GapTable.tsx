"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import type { DateWindow } from "@/components/admin/insights/period";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { GAP_STATUSES, GapDrawer } from "@/components/admin/quality/GapDrawer";
import { Button } from "@/components/ui/Button";
import { DataTable } from "@/components/ui/table/DataTable";
import type { TableColumn } from "@/components/ui/table/types";
import { useUrlFilter, useUrlPage } from "@/components/ui/use-url-state";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  detectKnowledgeGaps,
  listKnowledgeGaps,
  type GapStatus,
  type GapType,
  type KnowledgeGapResponse,
} from "@/lib/api/query-analytics";

const PAGE_SIZE = 25;
const TYPES: readonly GapType[] = [
  "no_answer",
  "low_confidence",
  "bad_feedback",
  "stale_citation",
  "missing_source",
];

/** Topics to work through, most relevant filters in view. */
export function GapTable({ window }: { window: DateWindow }) {
  const t = useTranslations("answerQuality.gaps");
  const figures = useFigures();
  const queryClient = useQueryClient();
  const [status, setStatus] = useUrlFilter<GapStatus>("status", GAP_STATUSES);
  const [type, setType] = useUrlFilter<GapType>("type", TYPES);
  const [page, setPage] = useUrlPage();
  const [opened, setOpened] = useState<KnowledgeGapResponse | null>(null);
  const query = {
    status: status ?? undefined,
    gap_type: type ?? undefined,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };
  const gaps = useQuery({
    queryKey: queryKeys.queryAnalytics.gaps(query),
    queryFn: () => listKnowledgeGaps(query),
  });
  const detect = useMutation({
    mutationFn: () =>
      detectKnowledgeGaps({ from_date: window.from, to_date: window.to }),
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: queryKeys.queryAnalytics.all,
      }),
  });

  const columns: TableColumn<KnowledgeGapResponse>[] = [
    {
      id: "topic",
      header: t("topic"),
      cell: (row) => <span dir="auto">{row.topic_label}</span>,
    },
    {
      id: "reason",
      hideOnPhone: true,
      header: t("reason"),
      cell: (row) => t(`types.${row.gap_type}`),
    },
    {
      id: "asked",
      hideOnPhone: true,
      header: t("asked"),
      align: "end",
      cell: (row) => figures.number(row.occurrence_count),
    },
    {
      id: "confidence",
      hideOnPhone: true,
      header: t("confidence"),
      align: "end",
      cell: (row) =>
        row.avg_confidence === null ? "-" : figures.percent(row.avg_confidence),
    },
    {
      id: "status",
      header: t("status"),
      cell: (row) => t(`statuses.${row.status}`),
    },
    {
      id: "foundBy",
      header: t("foundBy"),
      defaultHidden: true,
      cell: (row) => t(`sources.${row.gap_source}`),
    },
  ];

  return (
    <Section
      title={t("title")}
      description={t("hint")}
      actions={
        <Button loading={detect.isPending} onClick={() => detect.mutate()}>
          {t("detect")}
        </Button>
      }
    >
      {detect.data ? (
        <p role="status" className="text-app-ink-muted mb-3 text-sm">
          {t("detected", {
            created: detect.data.created,
            known: detect.data.skipped_duplicates,
          })}
        </p>
      ) : null}
      {detect.error ? (
        <p role="alert" className="text-app-danger mb-3 text-sm">
          {getApiErrorMessage(detect.error)}
        </p>
      ) : null}
      <DataTable
        label={t("title")}
        columns={columns}
        rows={gaps.data?.items ?? []}
        rowId={(row) => row.gap_id}
        onRowOpen={setOpened}
        filters={[
          {
            id: "status",
            label: t("status"),
            value: status,
            onChange: (next) => {
              setStatus(next as GapStatus | null);
              setPage(1);
            },
            options: GAP_STATUSES.map((value) => ({
              value,
              label: t(`statuses.${value}`),
            })),
          },
          {
            id: "type",
            label: t("reason"),
            value: type,
            onChange: (next) => {
              setType(next as GapType | null);
              setPage(1);
            },
            options: TYPES.map((value) => ({
              value,
              label: t(`types.${value}`),
            })),
          },
        ]}
        isLoading={gaps.isPending}
        error={gaps.error}
        onRetry={() => void gaps.refetch()}
        emptyTitle={t("empty")}
        emptyDescription={t("emptyHint")}
        paging={{
          kind: "pages",
          page,
          pageSize: PAGE_SIZE,
          total: gaps.data?.total ?? 0,
          onPageChange: setPage,
        }}
      />
      {opened ? (
        <GapDrawer
          key={opened.gap_id}
          gap={opened}
          onClose={() => setOpened(null)}
        />
      ) : null}
    </Section>
  );
}
