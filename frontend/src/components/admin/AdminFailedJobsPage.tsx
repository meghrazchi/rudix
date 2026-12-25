"use client";

import { Select } from "@/components/ui/Input";
import { Button } from "@/components/ui/Button";
import { useState } from "react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  bulkRetryFailedJobs,
  cancelFailedJob,
  getFailedJob,
  listFailedJobs,
  resolveFailedJob,
  retryFailedJob,
  type FailedJobStatus,
  type FailedJobSummary,
  type FailedJobsQuery,
} from "@/lib/api/failed-jobs";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

const JOB_TYPE_OPTIONS = [
  "",
  "extraction",
  "deletion_cleanup",
  "reindex",
  "evaluation",
  "dead_letter",
];

const STATUS_OPTIONS: (FailedJobStatus | "")[] = [
  "",
  "failed",
  "retrying",
  "resolved",
  "cancelled",
];

function statusBadgeClass(status: string): string {
  switch (status) {
    case "failed":
      return "bg-app-danger-soft text-app-danger";
    case "retrying":
      return "bg-app-warning-soft text-app-warning";
    case "resolved":
      return "bg-app-success-soft text-app-success";
    case "cancelled":
      return "bg-app-muted text-app-ink";
    default:
      return "bg-app-muted text-app-ink-muted";
  }
}

function StatusBadge({ status }: { status: string }) {
  const t = useTranslations("adminFailedJobs");
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-[10px] font-semibold tracking-wide uppercase ${statusBadgeClass(status)}`}
    >
      {t.has(`statuses.${status}`) ? t(`statuses.${status}`) : status}
    </span>
  );
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

function JobDetailDrawer({
  jobId,
  onClose,
  onAction,
}: {
  jobId: string;
  onClose: () => void;
  onAction: () => void;
}) {
  const t = useTranslations("adminFailedJobs");
  const queryClient = useQueryClient();
  const detailQuery = useQuery({
    queryKey: queryKeys.admin.failedJobDetail(jobId),
    queryFn: () => getFailedJob(jobId),
  });

  const retryMutation = useMutation({
    mutationFn: () => retryFailedJob(jobId),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.admin.failedJobs(),
      });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.admin.failedJobDetail(jobId),
      });
      onAction();
    },
  });

  const cancelMutation = useMutation({
    mutationFn: () => cancelFailedJob(jobId),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.admin.failedJobs(),
      });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.admin.failedJobDetail(jobId),
      });
      onAction();
    },
  });

  const resolveMutation = useMutation({
    mutationFn: () => resolveFailedJob(jobId),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.admin.failedJobs(),
      });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.admin.failedJobDetail(jobId),
      });
      onAction();
    },
  });

  const job = detailQuery.data;
  const isBusy =
    retryMutation.isPending ||
    cancelMutation.isPending ||
    resolveMutation.isPending;

  return (
    <div
      className="fixed inset-0 z-40 flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-label={t("drawer.title")}
    >
      <button
        type="button"
        className="app-focus bg-app-overlay absolute inset-0 rounded"
        onClick={onClose}
        aria-label={t("drawer.closeDrawer")}
      />
      <aside className="bg-app-surface relative z-50 flex h-full w-full max-w-lg flex-col overflow-y-auto">
        <header className="border-app-border flex items-center justify-between border-b px-5 py-4">
          <h2 className="text-app-ink text-lg font-semibold">
            {t("drawer.title")}
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="app-focus text-app-ink-muted hover:bg-app-subtle hover:text-app-ink rounded p-1"
            aria-label={t("actions.close")}
          >
            ✕
          </button>
        </header>

        {detailQuery.isLoading ? (
          <LoadingState
            compact
            title={t("states.loadingDetail")}
            className="p-8"
          />
        ) : detailQuery.isError ? (
          <div className="p-5">
            <ErrorState
              compact
              error={detailQuery.error}
              description={getApiErrorMessage(detailQuery.error)}
              onRetry={() => void detailQuery.refetch()}
            />
          </div>
        ) : job ? (
          <div className="flex flex-1 flex-col gap-5 p-5">
            <section className="space-y-2">
              <dl className="space-y-1 text-sm">
                <DrawerRow label={t("fields.status")}>
                  <StatusBadge status={job.status} />
                </DrawerRow>
                <DrawerRow label={t("fields.jobType")}>
                  {t.has(`jobTypes.${job.job_type}`)
                    ? t(`jobTypes.${job.job_type}`)
                    : job.job_type}
                </DrawerRow>
                <DrawerRow label={t("fields.taskName")}>
                  <code className="bg-app-subtle text-app-accent rounded px-1 text-[13px]">
                    {job.task_name}
                  </code>
                </DrawerRow>
                <DrawerRow label={t("fields.queue")}>
                  {job.queue_name ?? "—"}
                </DrawerRow>
                <DrawerRow label={t("fields.attempts")}>
                  {job.attempt_count}
                </DrawerRow>
                <DrawerRow label={t("fields.retryable")}>
                  {job.is_retryable
                    ? t("values.yes")
                    : t("values.notIdempotent")}
                </DrawerRow>
                {job.entity_type ? (
                  <DrawerRow
                    label={t("fields.relatedEntity", { type: job.entity_type })}
                  >
                    <span className="font-mono text-[13px]">
                      {job.entity_id}
                    </span>
                  </DrawerRow>
                ) : null}
                <DrawerRow label={t("fields.errorCode")}>
                  {job.error_code ?? "—"}
                </DrawerRow>
                <DrawerRow label={t("fields.lastAttempted")}>
                  {formatDateTime(job.last_attempted_at)}
                </DrawerRow>
                <DrawerRow label={t("fields.created")}>
                  {formatDateTime(job.created_at)}
                </DrawerRow>
                {job.resolved_at ? (
                  <DrawerRow label={t("fields.resolved")}>
                    {formatDateTime(job.resolved_at)}
                  </DrawerRow>
                ) : null}
              </dl>
            </section>

            {job.error_message ? (
              <section>
                <p className="text-app-ink-muted mb-1 text-[13px] font-semibold">
                  {t("fields.errorMessage")}
                </p>
                <pre className="border-app-border bg-app-surface text-app-ink max-h-32 overflow-auto rounded-lg border p-3 text-[13px] whitespace-pre-wrap">
                  {job.error_message}
                </pre>
              </section>
            ) : null}

            <section className="flex flex-wrap gap-2">
              {job.status === "failed" && job.is_retryable ? (
                <Button
                  onClick={() => retryMutation.mutate()}
                  disabled={isBusy}
                  variant="primary"
                >
                  {retryMutation.isPending
                    ? t("actions.retrying")
                    : t("actions.retry")}
                </Button>
              ) : null}
              {job.status !== "cancelled" && job.status !== "resolved" ? (
                <Button
                  onClick={() => cancelMutation.mutate()}
                  disabled={isBusy}
                >
                  {cancelMutation.isPending
                    ? t("actions.cancelling")
                    : t("actions.cancel")}
                </Button>
              ) : null}
              {job.status !== "resolved" ? (
                <Button
                  onClick={() => resolveMutation.mutate()}
                  disabled={isBusy}
                >
                  {resolveMutation.isPending
                    ? t("actions.resolving")
                    : t("actions.markResolved")}
                </Button>
              ) : null}
            </section>

            {retryMutation.isError ? (
              <ErrorNotice message={getApiErrorMessage(retryMutation.error)} />
            ) : null}
            {cancelMutation.isError ? (
              <ErrorNotice message={getApiErrorMessage(cancelMutation.error)} />
            ) : null}
            {resolveMutation.isError ? (
              <ErrorNotice
                message={getApiErrorMessage(resolveMutation.error)}
              />
            ) : null}

            {job.audit_log.length > 0 ? (
              <section>
                <p className="text-app-ink-muted mb-2 text-[13px] font-semibold">
                  {t("drawer.auditLog")}
                </p>
                <ul className="space-y-1">
                  {job.audit_log.map((entry) => (
                    <li
                      key={entry.id}
                      className="border-app-border bg-app-surface rounded-lg border px-3 py-2 text-[13px]"
                    >
                      <span className="text-app-ink font-semibold">
                        {entry.action}
                      </span>
                      {entry.note ? (
                        <span className="text-app-ink-muted ms-1">
                          ({entry.note})
                        </span>
                      ) : null}
                      <span className="text-app-ink-subtle ms-2">
                        {formatDateTime(entry.created_at)}
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
          </div>
        ) : null}
      </aside>
    </div>
  );
}

function DrawerRow({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="border-app-border bg-app-surface flex items-start justify-between gap-3 rounded-lg border px-3 py-2">
      <dt className="text-app-ink shrink-0">{label}</dt>
      <dd className="text-app-ink text-end">{children}</dd>
    </div>
  );
}

function ErrorNotice({ message }: { message: string }) {
  return (
    <p className="border-app-danger bg-app-danger-soft text-app-danger rounded-lg border px-3 py-2 text-sm">
      {message}
    </p>
  );
}

function JobRow({
  job,
  selected,
  onSelect,
  onOpen,
}: {
  job: FailedJobSummary;
  selected: boolean;
  onSelect: (checked: boolean) => void;
  onOpen: () => void;
}) {
  const t = useTranslations("adminFailedJobs");
  return (
    <tr className="border-app-border hover:bg-app-subtle border-b">
      <td className="px-3 py-2 text-center">
        <input
          type="checkbox"
          checked={selected}
          onChange={(e) => onSelect(e.target.checked)}
          aria-label={t("table.selectJob", { id: job.id })}
          className="app-focus accent-app-accent h-4 w-4 shrink-0"
        />
      </td>
      <td className="px-3 py-2">
        <StatusBadge status={job.status} />
      </td>
      <td className="text-app-ink px-3 py-2 text-sm">
        {t.has(`jobTypes.${job.job_type}`)
          ? t(`jobTypes.${job.job_type}`)
          : job.job_type}
      </td>
      <td className="px-3 py-2">
        <code className="bg-app-subtle text-app-accent rounded px-1 text-[13px]">
          {job.task_name}
        </code>
      </td>
      <td className="text-app-ink px-3 py-2 text-sm">
        {job.error_code ?? "—"}
      </td>
      <td className="text-app-ink px-3 py-2 text-center text-sm">
        {job.attempt_count}
      </td>
      <td className="text-app-ink-muted px-3 py-2 text-sm">
        {formatDateTime(job.created_at)}
      </td>
      <td className="px-3 py-2 text-end">
        <Button onClick={onOpen} size="sm">
          {t("actions.view")}
        </Button>
      </td>
    </tr>
  );
}

export function AdminFailedJobsPage() {
  const t = useTranslations("adminFailedJobs");
  const { state } = useAuthSession();
  const role = state.session?.role;
  const isAdminUser = canViewAdminUsage(role);

  const queryClient = useQueryClient();

  const [jobTypeFilter, setJobTypeFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<FailedJobStatus | "">("");
  const [retryableOnly, setRetryableOnly] = useState(false);
  const [page, setPage] = useState(1);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [openJobId, setOpenJobId] = useState<string | null>(null);
  const [bulkError, setBulkError] = useState<string | null>(null);

  const query: FailedJobsQuery = {
    page,
    page_size: 25,
    ...(jobTypeFilter ? { job_type: jobTypeFilter } : {}),
    ...(statusFilter ? { status: statusFilter } : {}),
    ...(retryableOnly ? { retryable_only: true } : {}),
  };

  const listQuery = useQuery({
    queryKey: queryKeys.admin.failedJobs(query as Record<string, unknown>),
    queryFn: () => listFailedJobs(query),
    enabled: isAdminUser,
  });

  const bulkRetryMutation = useMutation({
    mutationFn: () => bulkRetryFailedJobs(Array.from(selectedIds)),
    onSuccess: () => {
      setSelectedIds(new Set());
      setBulkError(null);
      void queryClient.invalidateQueries({
        queryKey: queryKeys.admin.failedJobs(),
      });
    },
    onError: (err) => {
      setBulkError(getApiErrorMessage(err));
    },
  });

  if (!isAdminUser) {
    return (
      <section className="px-4 py-5 lg:px-8 lg:py-8">
        <ForbiddenState
          title={t("access.restrictedTitle")}
          description={t("access.restrictedDescription")}
          compact={false}
        />
      </section>
    );
  }

  const items = listQuery.data?.items ?? [];
  const total = listQuery.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / 25));
  const allPageSelected =
    items.length > 0 && items.every((j) => selectedIds.has(j.id));

  function toggleAll(checked: boolean) {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      for (const j of items) {
        if (checked) next.add(j.id);
        else next.delete(j.id);
      }
      return next;
    });
  }

  function toggleOne(id: string, checked: boolean) {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  return (
    <section className="space-y-6 px-4 py-5 lg:px-8 lg:py-8">
      {openJobId ? (
        <JobDetailDrawer
          jobId={openJobId}
          onClose={() => setOpenJobId(null)}
          onAction={() => setOpenJobId(null)}
        />
      ) : null}

      <header className="border-app-border bg-app-surface rounded-lg border p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="text-app-ink-muted mb-1 text-[13px] font-semibold">
              {t("header.eyebrow")}
            </p>
            <h1 className="text-app-ink mb-2 text-2xl font-semibold lg:text-3xl">
              {t("header.title")}
            </h1>
            <p className="text-app-ink-muted max-w-3xl text-sm">
              {t("header.description")}
            </p>
          </div>
          <Button
            onClick={() => void listQuery.refetch()}
            disabled={listQuery.isFetching}
            size="sm"
          >
            {listQuery.isFetching
              ? t("actions.refreshing")
              : t("actions.refresh")}
          </Button>
        </div>
      </header>

      <div className="border-app-border bg-app-surface rounded-lg border">
        <div className="border-app-border flex flex-wrap items-end gap-3 border-b px-5 py-4">
          <label className="text-app-ink flex flex-col gap-1 text-[13px] font-semibold">
            {t("fields.jobType")}
            <Select
              value={jobTypeFilter}
              onChange={(e) => {
                setJobTypeFilter(e.target.value);
                setPage(1);
                setSelectedIds(new Set());
              }}
            >
              {JOB_TYPE_OPTIONS.map((value) => (
                <option key={value} value={value}>
                  {value ? t(`jobTypes.${value}`) : t("filters.allTypes")}
                </option>
              ))}
            </Select>
          </label>

          <label className="text-app-ink flex flex-col gap-1 text-[13px] font-semibold">
            {t("fields.status")}
            <Select
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as FailedJobStatus | "");
                setPage(1);
                setSelectedIds(new Set());
              }}
            >
              {STATUS_OPTIONS.map((value) => (
                <option key={value} value={value}>
                  {value ? t(`statuses.${value}`) : t("filters.allStatuses")}
                </option>
              ))}
            </Select>
          </label>

          <label className="text-app-ink flex items-center gap-2 text-sm font-semibold">
            <input
              type="checkbox"
              checked={retryableOnly}
              onChange={(e) => {
                setRetryableOnly(e.target.checked);
                setPage(1);
                setSelectedIds(new Set());
              }}
              className="app-focus accent-app-accent h-4 w-4 shrink-0"
            />
            {t("filters.retryableOnly")}
          </label>

          <div className="ms-auto flex items-center gap-2">
            {selectedIds.size > 0 ? (
              <Button
                onClick={() => bulkRetryMutation.mutate()}
                disabled={bulkRetryMutation.isPending}
                variant="primary"
                size="sm"
              >
                {bulkRetryMutation.isPending
                  ? t("actions.retrying")
                  : t("actions.bulkRetry", { count: selectedIds.size })}
              </Button>
            ) : null}
          </div>
        </div>

        {bulkError ? (
          <div className="border-app-border border-b px-5 py-3">
            <ErrorNotice message={bulkError} />
          </div>
        ) : null}

        {listQuery.isLoading ? (
          <LoadingState
            compact
            title={t("states.loadingList")}
            className="px-5 py-8"
          />
        ) : listQuery.isError ? (
          <div className="p-5">
            <ErrorState
              compact
              error={listQuery.error}
              description={getApiErrorMessage(listQuery.error)}
              onRetry={() => void listQuery.refetch()}
            />
          </div>
        ) : items.length === 0 ? (
          <p className="text-app-ink-muted px-5 py-8 text-center text-sm">
            {t("states.empty")}
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-start text-sm">
              <thead className="border-app-border bg-app-surface text-app-ink-muted border-b text-[13px] font-semibold">
                <tr>
                  <th className="px-3 py-2 text-center">
                    <input
                      type="checkbox"
                      checked={allPageSelected}
                      onChange={(e) => toggleAll(e.target.checked)}
                      aria-label={t("table.selectAll")}
                      className="app-focus accent-app-accent h-4 w-4 shrink-0"
                    />
                  </th>
                  <th className="px-3 py-2">{t("fields.status")}</th>
                  <th className="px-3 py-2">{t("fields.type")}</th>
                  <th className="px-3 py-2">{t("fields.task")}</th>
                  <th className="px-3 py-2">{t("fields.errorCode")}</th>
                  <th className="px-3 py-2 text-center">
                    {t("fields.attempts")}
                  </th>
                  <th className="px-3 py-2">{t("fields.created")}</th>
                  <th className="px-3 py-2" />
                </tr>
              </thead>
              <tbody>
                {items.map((job) => (
                  <JobRow
                    key={job.id}
                    job={job}
                    selected={selectedIds.has(job.id)}
                    onSelect={(checked) => toggleOne(job.id, checked)}
                    onOpen={() => setOpenJobId(job.id)}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}

        {total > 25 ? (
          <div className="border-app-border flex items-center justify-between border-t px-5 py-3">
            <p className="text-app-ink-muted text-[13px]">
              {t("pagination.summary", { total, page, totalPages })}
            </p>
            <div className="flex gap-2">
              <Button
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page === 1}
                size="sm"
              >
                <span aria-hidden="true" className="rtl:rotate-180">
                  ←
                </span>{" "}
                {t("actions.previous")}
              </Button>
              <Button
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                disabled={page === totalPages}
                size="sm"
              >
                {t("actions.next")}{" "}
                <span aria-hidden="true" className="rtl:rotate-180">
                  →
                </span>
              </Button>
            </div>
          </div>
        ) : null}
      </div>
    </section>
  );
}
