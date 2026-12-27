"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { AdminTable } from "@/components/admin/kit/AdminTable";
import { When } from "@/components/admin/kit/When";
import { useRunTitle } from "@/components/evaluations/runs/use-run-title";
import { useMoneyText } from "@/components/evaluations/shared/metrics";
import { overallScore } from "@/components/evaluations/shared/recent-results";
import { useQuestionSets } from "@/components/evaluations/shared/use-question-sets";
import { useRunListInterval } from "@/components/evaluations/shared/use-recent-results";
import {
  readPage,
  useUrlState,
} from "@/components/evaluations/shared/use-url-state";
import {
  RUN_STATUSES,
  RunState,
  useScoreText,
} from "@/components/evaluations/shared/words";
import type { TableColumn } from "@/components/ui/table/types";
import { listRuns, type RunSummaryRow } from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";
import { isActiveRun, percent } from "@/lib/evaluations/run-format";

const PAGE_SIZE = 25;

/** Checks, newest first: of one set, or of all with a filter for the set. */
export function RunsTable({ setId }: { setId?: string }) {
  const t = useTranslations("evaluations");
  const money = useMoneyText();
  const scoreText = useScoreText();
  const title = useRunTitle();
  const { read, write } = useUrlState();
  const status = RUN_STATUSES.find((value) => value === read("status")) ?? null;
  const chosenSet = setId ?? read("set");
  const page = readPage(read("runsPage"));
  const sets = useQuestionSets(!setId);
  const params = {
    status: status ?? undefined,
    evaluation_set_id: chosenSet ?? undefined,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };
  const interval = useRunListInterval();
  const runs = useQuery({
    queryKey: queryKeys.evaluations.runs(params),
    queryFn: () => listRuns(params),
    refetchInterval: interval,
  });
  const names = new Map(
    sets.data?.items.map((set) => [set.evaluation_set_id, set.name]),
  );
  const total = runs.data?.total ?? 0;

  const columns: TableColumn<RunSummaryRow>[] = [
    {
      id: "check",
      header: t("runs.check"),
      cell: (run) => (
        <Link
          href={`/evaluations/runs/${run.evaluation_run_id}`}
          className="app-focus rounded hover:underline"
        >
          <bdi>{title(run)}</bdi>
        </Link>
      ),
    },
    {
      id: "result",
      header: t("runs.result"),
      align: "end",
      cell: (run) => scoreText(overallScore(run)),
    },
    {
      id: "status",
      header: t("runs.status"),
      cell: (run) => {
        const progress = run.progress;
        return isActiveRun(run.status) && progress?.items_total ? (
          t("runs.progress", {
            percent: percent(progress.items_done, progress.items_total),
          })
        ) : (
          <RunState status={run.status} outcome={run.outcome} />
        );
      },
    },
    {
      id: "started",
      header: t("runs.started"),
      cell: (run) => <When value={run.started_at ?? run.created_at} />,
    },
    {
      id: "cost",
      header: t("runs.cost"),
      align: "end",
      hideOnPhone: true,
      cell: (run) => money(run.totals?.cost_usd),
    },
  ];
  if (!setId) {
    columns.splice(1, 0, {
      id: "set",
      header: t("runs.set"),
      cell: (run) => <bdi>{names.get(run.evaluation_set_id) ?? "-"}</bdi>,
    });
  }

  return (
    <AdminTable
      label={t("runs.title")}
      columns={columns}
      columnChoice={false}
      rows={runs.data?.items ?? []}
      rowId={(run) => run.evaluation_run_id}
      rowLabel={title}
      filters={[
        {
          id: "status",
          label: t("runs.status"),
          value: status,
          onChange: (value) => write({ status: value, runsPage: null }),
          options: RUN_STATUSES.map((value) => ({
            value,
            label: t(`status.${value}`),
          })),
        },
        ...(setId
          ? []
          : [
              {
                id: "set",
                label: t("runs.set"),
                value: chosenSet,
                onChange: (value: string | null) =>
                  write({ set: value, runsPage: null }),
                options: [...names].map(([value, label]) => ({
                  value,
                  label,
                })),
              },
            ]),
      ]}
      paging={
        total > PAGE_SIZE
          ? {
              kind: "pages",
              page,
              pageSize: PAGE_SIZE,
              total,
              onPageChange: (next) => write({ runsPage: String(next) }),
            }
          : undefined
      }
      isLoading={runs.isLoading}
      error={runs.error}
      onRetry={() => void runs.refetch()}
      emptyTitle={t("runs.emptyTitle")}
      emptyDescription={t("runs.emptyHint")}
    />
  );
}
