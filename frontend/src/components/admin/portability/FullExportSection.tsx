"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FullExportForm } from "@/components/admin/portability/FullExportForm";
import { FullExportJobPanel } from "@/components/admin/portability/FullExportJobPanel";
import { NotTransferredList } from "@/components/admin/portability/NotTransferredList";
import { PortabilityErrorAlert } from "@/components/admin/portability/errors";
import { triggerBlobDownload } from "@/components/admin/portability/download";
import {
  orgJobsKey,
  useOrgJobs,
} from "@/components/admin/portability/useOrgJobs";
import {
  ReauthCancelledError,
  useReauth,
} from "@/components/admin/model-keys/useReauth";
import { LoadingState } from "@/components/states/LoadingState";
import { ErrorState } from "@/components/states/ErrorState";
import { PermissionGate } from "@/components/layout/PermissionGate";
import {
  buildFullExportRequest,
  cancelPortabilityJob,
  createFullExport,
  downloadFullExport,
} from "@/lib/api/org-portability";
import { useFeatureFlags } from "@/lib/use-feature-flags";
import type { ExportFormValues } from "@/lib/schemas/org-portability";

export const EXPORT_PERMISSION = "organization_data:export";

function FullExportBody() {
  const t = useTranslations("adminPortability.full");
  const queryClient = useQueryClient();
  const reauth = useReauth(t("reauthDescription"));
  const [actionError, setActionError] = useState<unknown>(null);
  const jobs = useOrgJobs(true);
  const latest = jobs.data?.items.find(
    (job) => job.kind === "full" && job.job_type === "export",
  );
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: orgJobsKey() });

  const create = useMutation({
    mutationFn: (values: ExportFormValues) =>
      reauth.runWithReauth((token) =>
        createFullExport(buildFullExportRequest(values), token),
      ),
    onSuccess: async () => {
      setActionError(null);
      await refresh();
    },
    onError: (error) => {
      if (!(error instanceof ReauthCancelledError)) setActionError(error);
    },
  });
  const download = useMutation({
    mutationFn: async (jobId: string) => ({
      jobId,
      blob: await downloadFullExport(jobId),
    }),
    onSuccess: ({ jobId, blob }) =>
      triggerBlobDownload(blob, `rudix-organization-${jobId}.rudix`),
    onError: setActionError,
  });
  const cancel = useMutation({
    mutationFn: (jobId: string) => cancelPortabilityJob(jobId),
    onSuccess: refresh,
    onError: setActionError,
  });

  return (
    <section
      aria-labelledby="full-export-title"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2
            id="full-export-title"
            className="text-lg font-bold text-slate-950"
          >
            {t("title")}
          </h2>
          <p className="mt-1 text-sm text-slate-500">{t("description")}</p>
        </div>
        <span className="rounded-full bg-indigo-50 px-2 py-1 text-[10px] font-bold text-indigo-700 uppercase">
          {t("ownerOnly")}
        </span>
      </div>

      <div className="mt-5 space-y-5">
        <NotTransferredList />
        {actionError ? <PortabilityErrorAlert error={actionError} /> : null}
        <FullExportForm
          pending={create.isPending}
          onSubmit={(values) =>
            create.mutateAsync(values).then(
              () => true,
              () => false,
            )
          }
        />

        {jobs.isLoading ? (
          <LoadingState
            title={t("states.loadingTitle")}
            description={t("states.loadingDescription")}
          />
        ) : jobs.isError ? (
          <ErrorState
            title={t("states.errorTitle")}
            error={jobs.error}
            onRetry={() => void jobs.refetch()}
          />
        ) : latest ? (
          <FullExportJobPanel
            job={latest}
            downloading={download.isPending}
            cancelling={cancel.isPending}
            onDownload={() => download.mutate(latest.job_id)}
            onCancel={() => cancel.mutate(latest.job_id)}
          />
        ) : (
          <p className="text-sm text-slate-500">{t("states.empty")}</p>
        )}
      </div>
      {reauth.reauthDialog}
    </section>
  );
}

/** Owners only, and only while the `organization_full_export` flag is on. */
export function FullExportSection() {
  const flags = useFeatureFlags();
  if (!flags.flags.organization_full_export) return null;
  return (
    <PermissionGate permissions={EXPORT_PERMISSION}>
      <FullExportBody />
    </PermissionGate>
  );
}
