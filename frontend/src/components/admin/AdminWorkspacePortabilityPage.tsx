"use client";

import { useMemo, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";

import { AdminPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import {
  formatByteCount,
  triggerBlobDownload,
} from "@/components/admin/portability/download";
import {
  FullExportSection,
  OrgImportWizard,
} from "@/components/admin/portability/PortabilitySectionsLazy";
import {
  SettingsExportForm,
  SettingsImportForm,
} from "@/components/admin/portability/SettingsForms";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import type { TableColumn } from "@/components/ui/table/types";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  createWorkspaceExport,
  createWorkspaceImport,
  downloadWorkspacePortabilityArtifact,
  listWorkspacePortabilityJobs,
  type WorkspacePortabilityJob,
} from "@/lib/api/workspace-portability";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";
import { useAuthSession } from "@/lib/use-auth-session";

type Job = WorkspacePortabilityJob;
const JOBS_QUERY = { limit: 25, offset: 0 };
const JOBS_KEY = queryKeys.admin.portabilityJobs(JOBS_QUERY);
const FAILED = new Set<Job["status"]>(["failed", "validation_failed"]);
const rowId = (job: Job) => job.job_id;

/** Export and import of settings, and of the whole organization. */
export function AdminWorkspacePortabilityPage({
  children,
}: {
  /** Further sections, for example closing the organization. */
  children?: ReactNode;
}) {
  const t = useTranslations("adminPortability");
  const role = useAuthSession().state.session?.role;
  if (!canViewAdminUsage(role)) {
    return (
      <ForbiddenState
        title={t("access.restrictedTitle")}
        description={t("access.restrictedDescription")}
      />
    );
  }
  return (
    <AdminPage page="dataExport" width="narrow">
      <div className="space-y-12">
        <SettingsTransfer />
        <FullExportSection />
        <OrgImportWizard />
        {children}
      </div>
    </AdminPage>
  );
}

function SettingsTransfer() {
  const t = useTranslations("adminPortability");
  const locale = useLocale();
  const queryClient = useQueryClient();
  const [form, setForm] = useState<"export" | "import" | null>(null);
  const interval = useRealtimeAwareInterval(10_000, { covered: false });
  const jobsQuery = useQuery({
    queryKey: JOBS_KEY,
    queryFn: () => listWorkspacePortabilityJobs(JOBS_QUERY),
    refetchInterval: interval,
    refetchIntervalInBackground: false,
  });
  const onSuccess = () => {
    setForm(null);
    return queryClient.invalidateQueries({ queryKey: JOBS_KEY });
  };
  const exportMutation = useMutation({
    mutationFn: createWorkspaceExport,
    onSuccess,
  });
  const importMutation = useMutation({
    mutationFn: createWorkspaceImport,
    onSuccess,
  });
  const downloadMutation = useMutation({
    mutationFn: (job: Job) => downloadWorkspacePortabilityArtifact(job.job_id),
    onSuccess: (blob, job) =>
      triggerBlobDownload(
        blob,
        job.artifact_filename ?? `rudix-portability-${job.job_id}.json`,
      ),
  });
  const open = (next: "export" | "import") => {
    exportMutation.reset();
    importMutation.reset();
    setForm(next);
  };

  const columns = useMemo<TableColumn<Job>[]>(
    () => [
      {
        id: "type",
        header: t("fields.type"),
        cell: (job) => t(`jobTypes.${job.job_type}`),
      },
      {
        id: "status",
        header: t("fields.status"),
        cell: (job) => (
          <>
            <StateText
              tone={FAILED.has(job.status) ? "danger" : "neutral"}
              label={t(`statuses.${job.status}`)}
            />
            {[...job.validation_errors, ...job.warnings]
              .slice(0, 1)
              .map((issue) => (
                <span
                  key={issue.message}
                  className="text-app-ink-muted block text-sm"
                >
                  {issue.message}
                </span>
              ))}
          </>
        ),
      },
      {
        id: "sections",
        header: t("fields.sections"),
        cell: (job) => (
          <span className="text-app-ink-muted">
            {job.requested_sections
              .map((section) =>
                t.has(`sections.${section}`)
                  ? t(`sections.${section}`)
                  : section.replace(/_/g, " "),
              )
              .join(", ") || "-"}
          </span>
        ),
      },
      {
        id: "records",
        header: t("fields.records"),
        align: "end",
        cell: (job) =>
          `${job.records_processed.toLocaleString(locale)}${
            job.records_failed > 0
              ? t("jobs.failedRecords", {
                  count: job.records_failed.toLocaleString(locale),
                })
              : ""
          }`,
      },
      {
        id: "size",
        header: t("fields.size"),
        align: "end",
        defaultHidden: true,
        cell: (job) =>
          job.artifact_size_bytes == null
            ? "-"
            : formatByteCount(job.artifact_size_bytes),
      },
      {
        id: "created",
        header: t("fields.created"),
        cell: (job) => <When value={job.created_at} />,
      },
    ],
    [t, locale],
  );

  return (
    <Section
      title={t("header.title")}
      description={t("header.description")}
      actions={
        <>
          <Button onClick={() => open("import")}>{t("import.title")}</Button>
          <Button variant="primary" onClick={() => open("export")}>
            {t("export.title")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {downloadMutation.isError ? (
          <Notice tone="danger" onDismiss={() => downloadMutation.reset()}>
            {getApiErrorMessage(downloadMutation.error)}
          </Notice>
        ) : null}
        <AdminTable
          label={t("jobs.title")}
          columns={columns}
          rows={jobsQuery.data?.items ?? []}
          rowId={rowId}
          rowLabel={(job) => t(`jobTypes.${job.job_type}`)}
          rowActions={(job) =>
            job.download_available
              ? [
                  {
                    label: t("actions.download"),
                    disabled: downloadMutation.isPending,
                    onSelect: () => downloadMutation.mutate(job),
                  },
                ]
              : []
          }
          isLoading={jobsQuery.isLoading}
          error={jobsQuery.error}
          onRetry={() => void jobsQuery.refetch()}
          emptyTitle={t("states.emptyTitle")}
        />
      </div>
      {form === "export" ? (
        <SettingsExportForm
          pending={exportMutation.isPending}
          error={
            exportMutation.isError
              ? getApiErrorMessage(exportMutation.error)
              : null
          }
          onSubmit={(sections, maxRows) =>
            exportMutation.mutate({ sections, max_rows_per_section: maxRows })
          }
          onClose={() => setForm(null)}
        />
      ) : null}
      {form === "import" ? (
        <SettingsImportForm
          pending={importMutation.isPending}
          error={
            importMutation.isError
              ? getApiErrorMessage(importMutation.error)
              : null
          }
          onSubmit={(artifact, apply) =>
            importMutation.mutate({ artifact, apply })
          }
          onClose={() => setForm(null)}
        />
      ) : null}
    </Section>
  );
}
