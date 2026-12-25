"use client";

import { Button } from "@/components/ui/Button";
import { Input, Textarea } from "@/components/ui/Input";
import { useMemo, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  FullExportSection,
  OrgImportWizard,
} from "@/components/admin/portability/PortabilitySectionsLazy";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";
import {
  DEFAULT_WORKSPACE_EXPORT_SECTIONS,
  createWorkspaceExport,
  createWorkspaceImport,
  downloadWorkspacePortabilityArtifact,
  listWorkspacePortabilityJobs,
  type WorkspaceExportSection,
  type WorkspacePortabilityJob,
  type WorkspacePortabilityStatus,
} from "@/lib/api/workspace-portability";
import { canViewAdminUsage, formatInteger } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

function formatTimestamp(value: string | null, unavailable: string): string {
  if (!value) return unavailable;
  const timestamp = Date.parse(value);
  return Number.isNaN(timestamp) ? value : new Date(timestamp).toLocaleString();
}

function formatBytes(value: number | null, unavailable: string): string {
  if (value == null || !Number.isFinite(value)) return unavailable;
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function triggerDownload(blob: Blob, filename: string): void {
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  anchor.rel = "noopener";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(objectUrl);
}

function statusClass(status: WorkspacePortabilityStatus): string {
  if (status === "completed" || status === "validated") {
    return "bg-app-success-soft text-app-success";
  }
  if (status === "failed" || status === "validation_failed") {
    return "bg-app-danger-soft text-app-danger";
  }
  if (status === "expired") {
    return "bg-app-muted text-app-ink";
  }
  return "bg-app-warning-soft text-app-warning";
}

function parseImportArtifact(
  input: string,
  objectRequiredMessage: string,
): Record<string, unknown> {
  const parsed = JSON.parse(input) as unknown;
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error(objectRequiredMessage);
  }
  return parsed as Record<string, unknown>;
}

export function AdminWorkspacePortabilityPage() {
  const t = useTranslations("adminPortability");
  const { state } = useAuthSession();
  const queryClient = useQueryClient();
  const isAdminUser = canViewAdminUsage(state.session?.role);
  const [selectedSections, setSelectedSections] = useState<
    WorkspaceExportSection[]
  >(DEFAULT_WORKSPACE_EXPORT_SECTIONS);
  const [maxRows, setMaxRows] = useState(5000);
  const [importText, setImportText] = useState("");
  const [applyImport, setApplyImport] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const jobsQueryParams = useMemo(() => ({ limit: 25, offset: 0 }), []);
  const jobsInterval = useRealtimeAwareInterval(10_000, { covered: false });
  const jobsQuery = useQuery({
    queryKey: queryKeys.admin.portabilityJobs(jobsQueryParams),
    queryFn: () => listWorkspacePortabilityJobs(jobsQueryParams),
    enabled: isAdminUser,
    refetchInterval: jobsInterval,
    refetchIntervalInBackground: false,
  });

  const exportMutation = useMutation({
    mutationFn: () =>
      createWorkspaceExport({
        sections: selectedSections,
        max_rows_per_section: maxRows,
      }),
    onSuccess: async () => {
      setFormError(null);
      await queryClient.invalidateQueries({
        queryKey: queryKeys.admin.portabilityJobs(jobsQueryParams),
      });
    },
    onError: (error) => setFormError(getApiErrorMessage(error)),
  });

  const importMutation = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      createWorkspaceImport({ artifact: payload, apply: applyImport }),
    onSuccess: async () => {
      setFormError(null);
      await queryClient.invalidateQueries({
        queryKey: queryKeys.admin.portabilityJobs(jobsQueryParams),
      });
    },
    onError: (error) => setFormError(getApiErrorMessage(error)),
  });

  const downloadMutation = useMutation({
    mutationFn: (job: WorkspacePortabilityJob) =>
      downloadWorkspacePortabilityArtifact(job.job_id),
    onSuccess: (blob, job) => {
      triggerDownload(
        blob,
        job.artifact_filename ?? `rudix-portability-${job.job_id}.json`,
      );
    },
    onError: (error) => setFormError(getApiErrorMessage(error)),
  });

  function toggleSection(section: WorkspaceExportSection): void {
    setSelectedSections((current) =>
      current.includes(section)
        ? current.filter((item) => item !== section)
        : [...current, section],
    );
  }

  function handleExport(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    if (selectedSections.length === 0) {
      setFormError(t("validation.selectSection"));
      return;
    }
    exportMutation.mutate();
  }

  function handleImport(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    try {
      const artifact = parseImportArtifact(
        importText,
        t("validation.objectRequired"),
      );
      importMutation.mutate(artifact);
    } catch (error) {
      setFormError(
        error instanceof Error ? error.message : t("validation.invalidJson"),
      );
    }
  }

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

  const jobs = jobsQuery.data?.items ?? [];

  return (
    <div className="bg-app-subtle flex-1 overflow-y-auto">
      <div className="mx-auto max-w-7xl space-y-8 px-4 py-8 lg:px-8">
        <header className="border-app-border flex flex-col justify-between gap-4 border-b pb-6 lg:flex-row lg:items-end">
          <div>
            <p className="text-app-accent text-[13px] font-semibold">
              {t("header.eyebrow")}
            </p>
            <h1 className="text-app-ink mt-2 text-3xl font-semibold">
              {t("header.title")}
            </h1>
            <p className="text-app-ink-muted mt-2 max-w-3xl text-sm leading-6">
              {t("header.description")}
            </p>
          </div>
          <div className="border-app-border bg-app-surface text-app-ink-muted rounded-lg border px-4 py-3 text-sm">
            <span className="text-app-ink font-semibold">
              {formatInteger(jobsQuery.data?.total ?? 0)}
            </span>{" "}
            {t("header.jobsTracked")}
          </div>
        </header>

        {formError ? (
          <div className="border-app-danger bg-app-danger-soft text-app-danger rounded-lg border px-4 py-3 text-sm">
            {formError}
          </div>
        ) : null}

        <section className="grid grid-cols-1 gap-6 lg:grid-cols-[1fr_1fr]">
          <form
            onSubmit={handleExport}
            className="border-app-border bg-app-surface rounded-lg border p-6"
          >
            <div className="flex items-start justify-between gap-4">
              <div>
                <h2 className="text-app-ink text-lg font-semibold">
                  {t("export.title")}
                </h2>
                <p className="text-app-ink-subtle mt-1 text-sm">
                  {t("export.description")}
                </p>
              </div>
              <span className="text-app-ink-muted text-[13px] font-semibold">
                {t("export.sanitized")}
              </span>
            </div>

            <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-2">
              {DEFAULT_WORKSPACE_EXPORT_SECTIONS.map((section) => (
                <label
                  key={section}
                  className="border-app-border text-app-ink hover:border-app-border flex cursor-pointer items-center gap-3 rounded-lg border px-3 py-2 text-sm"
                >
                  <input
                    type="checkbox"
                    checked={selectedSections.includes(section)}
                    onChange={() => toggleSection(section)}
                    className="app-focus accent-app-accent h-4 w-4 shrink-0"
                  />
                  {t(`sections.${section}`)}
                </label>
              ))}
            </div>

            <label className="text-app-ink mt-5 block text-sm font-medium">
              {t("export.maxRows")}
              <Input
                type="number"
                min={1}
                max={10000}
                value={maxRows}
                onChange={(event) =>
                  setMaxRows(Number.parseInt(event.target.value, 10) || 1)
                }
                className="mt-1"
              />
            </label>

            <Button
              type="submit"
              disabled={exportMutation.isPending}
              variant="primary"
              className="mt-6 w-full"
            >
              {exportMutation.isPending
                ? t("actions.creatingExport")
                : t("actions.createExport")}
            </Button>
          </form>

          <form
            onSubmit={handleImport}
            className="border-app-border bg-app-surface rounded-lg border p-6"
          >
            <h2 className="text-app-ink text-lg font-semibold">
              {t("import.title")}
            </h2>
            <p className="text-app-ink-subtle mt-1 text-sm">
              {t("import.description")}
            </p>
            <Textarea
              value={importText}
              onChange={(event) => setImportText(event.target.value)}
              rows={10}
              spellCheck={false}
              className="mt-5 font-mono"
              placeholder='{"schema_version":"rudix.workspace_export.v1","sections":{...}}'
            />
            <label className="text-app-ink mt-4 flex items-start gap-3 text-sm">
              <input
                type="checkbox"
                checked={applyImport}
                onChange={(event) => setApplyImport(event.target.checked)}
                className="app-focus accent-app-accent mt-0.5 h-4 w-4 shrink-0"
              />
              {t("import.applyRecords")}
            </label>
            <Button
              type="submit"
              disabled={
                importMutation.isPending || importText.trim().length === 0
              }
              className="mt-6 w-full"
            >
              {importMutation.isPending
                ? t("actions.validatingImport")
                : t("actions.validateImport")}
            </Button>
          </form>
        </section>

        <FullExportSection />
        <OrgImportWizard />

        <section className="border-app-border bg-app-surface rounded-lg border">
          <div className="border-app-border flex items-center justify-between border-b px-6 py-4">
            <div>
              <h2 className="text-app-ink text-lg font-semibold">
                {t("jobs.title")}
              </h2>
              <p className="text-app-ink-subtle text-sm">
                {t("jobs.description")}
              </p>
            </div>
            <Button onClick={() => void jobsQuery.refetch()} size="sm">
              {t("actions.refresh")}
            </Button>
          </div>

          <div className="p-6">
            {jobsQuery.isLoading ? (
              <LoadingState
                title={t("states.loadingTitle")}
                description={t("states.loadingDescription")}
              />
            ) : jobsQuery.isError ? (
              <ErrorState
                title={t("states.errorTitle")}
                error={jobsQuery.error}
                onRetry={() => void jobsQuery.refetch()}
              />
            ) : jobs.length === 0 ? (
              <EmptyState
                title={t("states.emptyTitle")}
                description={t("states.emptyDescription")}
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="divide-app-border min-w-full divide-y text-sm">
                  <thead className="text-app-ink-subtle text-start text-[13px] font-semibold">
                    <tr>
                      <th className="px-3 py-2">{t("fields.type")}</th>
                      <th className="px-3 py-2">{t("fields.status")}</th>
                      <th className="px-3 py-2">{t("fields.sections")}</th>
                      <th className="px-3 py-2">{t("fields.records")}</th>
                      <th className="px-3 py-2">{t("fields.artifact")}</th>
                      <th className="px-3 py-2">{t("fields.created")}</th>
                      <th className="px-3 py-2">{t("fields.actions")}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-app-border divide-y">
                    {jobs.map((job) => (
                      <tr key={job.job_id} className="align-top">
                        <td className="text-app-ink px-3 py-3 font-medium">
                          {t(`jobTypes.${job.job_type}`)}
                        </td>
                        <td className="px-3 py-3">
                          <span
                            className={`rounded-full px-2 py-1 text-xs font-semibold ${statusClass(job.status)}`}
                          >
                            {t(`statuses.${job.status}`)}
                          </span>
                          {job.validation_errors.length > 0 ? (
                            <p className="text-app-danger mt-2 text-[13px]">
                              {job.validation_errors[0]?.message}
                            </p>
                          ) : null}
                          {job.warnings.length > 0 ? (
                            <p className="text-app-warning mt-2 text-[13px]">
                              {job.warnings[0]?.message}
                            </p>
                          ) : null}
                        </td>
                        <td className="text-app-ink-muted max-w-xs px-3 py-3">
                          {job.requested_sections
                            .map((section) =>
                              t.has(`sections.${section}`)
                                ? t(`sections.${section}`)
                                : section.replace(/_/g, " "),
                            )
                            .join(", ") || t("values.unavailable")}
                        </td>
                        <td className="text-app-ink-muted px-3 py-3">
                          {formatInteger(job.records_processed)}
                          {job.records_failed > 0
                            ? t("jobs.failedRecords", {
                                count: formatInteger(job.records_failed),
                              })
                            : ""}
                        </td>
                        <td className="text-app-ink-muted px-3 py-3">
                          <span className="block">
                            {job.artifact_filename ?? t("values.unavailable")}
                          </span>
                          <span className="text-app-ink-subtle text-[13px]">
                            {formatBytes(
                              job.artifact_size_bytes,
                              t("values.unavailable"),
                            )}
                          </span>
                        </td>
                        <td className="text-app-ink-muted px-3 py-3">
                          {formatTimestamp(
                            job.created_at,
                            t("values.unavailable"),
                          )}
                        </td>
                        <td className="px-3 py-3">
                          <Button
                            disabled={
                              !job.download_available ||
                              downloadMutation.isPending
                            }
                            onClick={() => downloadMutation.mutate(job)}
                            size="sm"
                          >
                            {t("actions.download")}
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
