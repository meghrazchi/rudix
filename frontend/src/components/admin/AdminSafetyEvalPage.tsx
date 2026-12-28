"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { useFigures } from "@/components/admin/insights/use-figures";
import { SafetyRunDrawer } from "@/components/admin/safety/SafetyRunDrawer";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { ListTemplate } from "@/components/templates/ListTemplate";
import { PageContainer } from "@/components/templates/PageContainer";
import { Button } from "@/components/ui/Button";
import { DataTable } from "@/components/ui/table/DataTable";
import type { TableColumn } from "@/components/ui/table/types";
import { useUrlPage, useUrlState } from "@/components/ui/use-url-state";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  listSafetyEvalCases,
  listSafetyEvalRuns,
  triggerSafetyEvalRun,
  type SafetyEvalRunResponse,
} from "@/lib/api/safety-evals";
import { canViewAdminUsage } from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { useDebouncedValue } from "@/lib/pagination/useDebouncedValue";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";
import { useAuthSession } from "@/lib/use-auth-session";

const PAGE_SIZE = 20;
const RUNNING = ["running", "queued"];

/** Runs of the tests that attack the answers, newest first. */
export function AdminSafetyEvalPage() {
  const t = useTranslations("adminSafetyEvals");
  const nav = useTranslations("nav.items.safetyTests");
  const figures = useFigures();
  const queryClient = useQueryClient();
  const allowed = canViewAdminUsage(useAuthSession().state.session?.role);
  const [group, setGroup] = useUrlState("q", "");
  const [page, setPage] = useUrlPage();
  const [opened, setOpened] = useState<SafetyEvalRunResponse | null>(null);
  const suite = useDebouncedValue(group.trim()) || undefined;
  const query = {
    suite_name: suite,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };
  // Runs have no realtime event: ask again while one is running.
  const refetchInterval = useRealtimeAwareInterval(
    (state: { state: { data?: { items: { status: string }[] } } }) =>
      state.state.data?.items.some(({ status }) => RUNNING.includes(status))
        ? 5000
        : false,
    { covered: false },
  );
  const runs = useQuery({
    queryKey: ["safety-evals", "runs", "list", query],
    queryFn: () => listSafetyEvalRuns(query),
    enabled: allowed,
    refetchInterval,
    refetchIntervalInBackground: false,
  });
  const cases = useQuery({
    queryKey: ["safety-evals", "cases", "count", suite],
    queryFn: () => listSafetyEvalCases({ suite_name: suite, limit: 1 }),
    enabled: allowed,
  });
  const start = useMutation({
    mutationFn: () => triggerSafetyEvalRun({ suite_name: suite }),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ["safety-evals", "runs"] }),
  });
  if (!allowed || isForbiddenError(runs.error)) {
    return (
      <PageContainer>
        <ForbiddenState
          title={t("restricted")}
          description={t("restrictedDescription")}
          requestId={extractRequestIdFromError(runs.error)}
        />
      </PageContainer>
    );
  }

  const count = (value: number | null) =>
    value === null ? "-" : figures.number(value);
  const columns: TableColumn<SafetyEvalRunResponse>[] = [
    {
      id: "suite",
      header: t("suite"),
      cell: (run) => run.suite_name ?? t("allSuites"),
    },
    {
      id: "status",
      header: t("status"),
      cell: (run) => (
        <span
          className={run.status === "failed" ? "text-app-danger" : undefined}
        >
          {t.has(`statuses.${run.status}`)
            ? t(`statuses.${run.status}`)
            : run.status}
        </span>
      ),
    },
    {
      id: "passRate",
      header: t("passRate"),
      align: "end",
      cell: (run) =>
        run.pass_rate === null ? "-" : figures.percent(run.pass_rate),
    },
    {
      id: "failed",
      header: t("failedTests"),
      align: "end",
      cell: (run) => (
        <span className={run.fail_count ? "text-app-danger" : undefined}>
          {count(run.fail_count)}
        </span>
      ),
    },
    {
      id: "total",
      header: t("tests"),
      align: "end",
      cell: (run) => count(run.total_count),
    },
    {
      id: "started",
      hideOnPhone: true,
      header: t("started"),
      cell: (run) => <RelativeDate value={run.started_at ?? run.created_at} />,
    },
  ];

  return (
    <ListTemplate
      title={nav("label")}
      description={nav("description")}
      actions={
        <Button
          variant="primary"
          loading={start.isPending}
          onClick={() => start.mutate()}
        >
          {suite ? t("runSuite", { suite }) : t("runEval")}
        </Button>
      }
      summary={
        <>
          <Latest run={page === 1 ? runs.data?.items[0] : undefined} />
          {start.isSuccess ? (
            <p role="status" className="text-app-ink-muted text-sm">
              {t("runQueued")}
            </p>
          ) : null}
          {start.error ? (
            <p role="alert" className="text-app-danger text-sm">
              {getApiErrorMessage(start.error)}
            </p>
          ) : null}
        </>
      }
      overlay={
        opened ? (
          <SafetyRunDrawer run={opened} onClose={() => setOpened(null)} />
        ) : null
      }
    >
      <DataTable
        label={t("history")}
        columns={columns}
        rows={runs.data?.items ?? []}
        rowId={(run) => run.run_id}
        onRowOpen={setOpened}
        storageKey="safety-runs"
        search={{
          value: group,
          onChange: (next) => {
            setGroup(next);
            setPage(1);
          },
          placeholder: t("filterSuite"),
        }}
        toolbarActions={
          cases.data ? (
            <span className="text-app-ink-muted text-sm">
              {t("available", { count: cases.data.total })}
            </span>
          ) : null
        }
        isLoading={runs.isPending}
        error={runs.error}
        onRetry={() => void runs.refetch()}
        emptyTitle={t("empty")}
        emptyDescription={t("emptyHint")}
        paging={{
          kind: "pages",
          page,
          pageSize: PAGE_SIZE,
          total: runs.data?.total ?? 0,
          onPageChange: setPage,
        }}
      />
    </ListTemplate>
  );
}

/** Result of the newest finished run in one sentence. */
function Latest({ run }: { run: SafetyEvalRunResponse | undefined }) {
  const t = useTranslations("adminSafetyEvals");
  if (run?.status !== "completed" || !run.total_count) return null;
  const failed = run.fail_count ?? 0;
  return (
    <p className="text-app-ink text-base">
      {failed === 0
        ? t("latestGood", { total: run.total_count })
        : t("latestBad", { failed, total: run.total_count })}
    </p>
  );
}
