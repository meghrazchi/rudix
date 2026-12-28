"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import {
  JobDrawer,
  stepsOf,
  type JobStep,
} from "@/components/admin/processing/JobDrawer";
import {
  JOB_WORDS,
  jobTone,
  useJobWords,
} from "@/components/admin/processing/jobWords";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import type { TableColumn } from "@/components/ui/table/types";
import { useUrlFilter, useUrlPage } from "@/components/ui/use-url-state";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  bulkRetryFailedJobs,
  cancelFailedJob,
  listFailedJobs,
  resolveFailedJob,
  retryFailedJob,
  type FailedJobsQuery,
  type FailedJobSummary,
} from "@/lib/api/failed-jobs";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

const PAGE_SIZE = 25;
const STEP = {
  retry: retryFailedJob,
  cancel: cancelFailedJob,
  resolve: resolveFailedJob,
} as const;
const jobId = (job: FailedJobSummary) => job.id;

export function AdminFailedJobsPage() {
  const t = useTranslations("adminFailedJobs");
  const { state } = useAuthSession();
  if (!canViewAdminUsage(state.session?.role)) {
    return (
      <ForbiddenState
        title={t("access.restrictedTitle")}
        description={t("access.restrictedDescription")}
      />
    );
  }
  return <FailedJobs />;
}

function FailedJobs() {
  const t = useTranslations("adminFailedJobs");
  const word = useJobWords();
  const queryClient = useQueryClient();
  const [status, setStatus] = useUrlFilter<string>(
    "status",
    JOB_WORDS.statuses,
  );
  const [jobType, setJobType] = useUrlFilter<string>(
    "type",
    JOB_WORDS.jobTypes,
  );
  const [retryable, setRetryable] = useUrlFilter<string>("retryable", ["yes"]);
  const [page, setPage] = useUrlPage();
  const [openId, setOpenId] = useState<string | null>(null);

  const query = {
    page,
    page_size: PAGE_SIZE,
    ...(jobType ? { job_type: jobType } : {}),
    ...(status ? { status } : {}),
    ...(retryable ? { retryable_only: true } : {}),
  } as FailedJobsQuery;
  const listQuery = useQuery({
    queryKey: queryKeys.admin.failedJobs(query),
    queryFn: () => listFailedJobs(query),
  });
  const reload = () =>
    void queryClient.invalidateQueries({
      queryKey: queryKeys.admin.failedJobs(),
    });
  const stepMutation = useMutation({
    mutationFn: ({ id, step }: { id: string; step: JobStep }) => STEP[step](id),
    onSuccess: (_job, { id }) => {
      reload();
      void queryClient.invalidateQueries({
        queryKey: queryKeys.admin.failedJobDetail(id),
      });
    },
  });
  const bulkMutation = useMutation({
    mutationFn: ({ ids }: { ids: string[]; clear: () => void }) =>
      bulkRetryFailedJobs(ids),
    onSuccess: (_result, { clear }) => {
      clear();
      reload();
    },
  });

  const jobName = (job: FailedJobSummary) => word("jobTypes", job.job_type);
  const columns = useMemo<TableColumn<FailedJobSummary>[]>(
    () => [
      {
        id: "type",
        header: t("fields.type"),
        cell: (job) => word("jobTypes", job.job_type),
      },
      {
        id: "status",
        header: t("fields.status"),
        cell: (job) => (
          <StateText
            tone={jobTone(job.status)}
            label={word("statuses", job.status)}
          />
        ),
      },
      {
        id: "error",
        header: t("fields.errorCode"),
        cell: (job) => (
          <span className="break-all">{job.error_code ?? "-"}</span>
        ),
      },
      {
        id: "attempts",
        header: t("fields.attempts"),
        cell: (job) => job.attempt_count,
        align: "end",
      },
      {
        id: "created",
        header: t("fields.created"),
        cell: (job) => <When value={job.created_at} />,
      },
      {
        id: "task",
        header: t("fields.taskName"),
        cell: (job) => <span className="break-all">{job.task_name}</span>,
        defaultHidden: true,
      },
    ],
    [t, word],
  );

  const filter = (
    id: string,
    label: string,
    options: { value: string; label: string }[],
    value: string | null,
    set: (value: string | null) => void,
  ) => ({
    id,
    label,
    options,
    value,
    onChange: (next: string | null) => {
      set(next);
      setPage(1);
    },
  });
  const optionsOf = (group: "statuses" | "jobTypes") =>
    JOB_WORDS[group].map((value) => ({ value, label: word(group, value) }));
  const skipped = bulkMutation.data?.skipped.length ?? 0;
  const openJob = (id: string | null) => {
    stepMutation.reset();
    setOpenId(id);
  };
  return (
    <TabPage description={t("header.description")}>
      {bulkMutation.isError ? (
        <Notice tone="danger" onDismiss={() => bulkMutation.reset()}>
          {getApiErrorMessage(bulkMutation.error)}
        </Notice>
      ) : bulkMutation.data ? (
        <Notice
          tone={skipped > 0 ? "warning" : "success"}
          onDismiss={() => bulkMutation.reset()}
        >
          {t("bulkResult", {
            queued: bulkMutation.data.queued.length,
            skipped,
          })}
        </Notice>
      ) : null}
      {stepMutation.isError && openId === null ? (
        <Notice tone="danger" onDismiss={() => stepMutation.reset()}>
          {getApiErrorMessage(stepMutation.error)}
        </Notice>
      ) : null}
      <AdminTable
        label={t("header.title")}
        columns={columns}
        rows={listQuery.data?.items ?? []}
        rowId={jobId}
        rowLabel={jobName}
        onRowOpen={(job) => openJob(job.id)}
        rowActions={(job) =>
          stepsOf(job).map((step) => ({
            label: t(`steps.${step}`),
            onSelect: () => stepMutation.mutate({ id: job.id, step }),
          }))
        }
        bulkActions={(ids, clear) => (
          <Button
            size="sm"
            loading={bulkMutation.isPending}
            onClick={() => bulkMutation.mutate({ ids, clear })}
          >
            {t("steps.retry")}
          </Button>
        )}
        filters={[
          filter(
            "status",
            t("fields.status"),
            optionsOf("statuses"),
            status,
            setStatus,
          ),
          filter(
            "type",
            t("fields.type"),
            optionsOf("jobTypes"),
            jobType,
            setJobType,
          ),
        ]}
        moreFilters={[
          filter(
            "retryable",
            t("fields.retryable"),
            [{ value: "yes", label: t("filters.retryableOnly") }],
            retryable,
            setRetryable,
          ),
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
      {openId ? (
        <JobDrawer
          jobId={openId}
          onStep={(step) => stepMutation.mutate({ id: openId, step })}
          pendingStep={
            stepMutation.isPending ? stepMutation.variables.step : null
          }
          stepError={stepMutation.error}
          onClose={() => openJob(null)}
        />
      ) : null}
    </TabPage>
  );
}
