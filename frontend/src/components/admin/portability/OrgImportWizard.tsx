"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ImportApplyForm } from "@/components/admin/portability/ImportApplyForm";
import { ImportChecklist } from "@/components/admin/portability/ImportChecklist";
import { ImportPassphraseForm } from "@/components/admin/portability/ImportPassphraseForm";
import { ImportReportView } from "@/components/admin/portability/ImportReportView";
import { ImportUploadStep } from "@/components/admin/portability/ImportUploadStep";
import {
  PortabilityErrorAlert,
  jobFailureKey,
  stageKey,
} from "@/components/admin/portability/errors";
import {
  importStep,
  isOpenImport,
} from "@/components/admin/portability/importStep";
import {
  orgJobsKey,
  useOrgJobs,
} from "@/components/admin/portability/useOrgJobs";
import { PermissionGate } from "@/components/layout/PermissionGate";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import {
  applyImport,
  cancelPortabilityJob,
  getImportJob,
  probeImportApiEnabled,
  validateImport,
} from "@/lib/api/org-portability";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";

export const IMPORT_PERMISSION = "organization_data:import";
const ENABLED_KEY = ["admin", "portability", "import-enabled"] as const;
const IN_PROGRESS = new Set(["validating", "applying"]);

function WizardBody() {
  const t = useTranslations("adminPortability.full.import");
  const ft = useTranslations("adminPortability.full");
  const queryClient = useQueryClient();
  const jobs = useOrgJobs(true);
  const [pickedId, setPickedId] = useState<string | null>(null);
  const [dismissedId, setDismissedId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<unknown>(null);
  const interval = useRealtimeAwareInterval(3_000, { covered: false });

  const adopted = jobs.data?.items.find(
    (job) => isOpenImport(job) && job.job_id !== dismissedId,
  );
  const jobId = pickedId ?? adopted?.job_id ?? null;

  const view = useQuery({
    queryKey: ["admin", "portability", "import", jobId],
    queryFn: () => getImportJob(jobId as string),
    enabled: jobId !== null,
    refetchInterval: (query) => {
      const data = query.state.data;
      return data && IN_PROGRESS.has(importStep(data.job)) ? interval() : false;
    },
    refetchIntervalInBackground: false,
  });

  const refresh = async () => {
    setActionError(null);
    await Promise.all([
      queryClient.invalidateQueries({
        queryKey: ["admin", "portability", "import"],
      }),
      queryClient.invalidateQueries({ queryKey: orgJobsKey() }),
    ]);
  };

  // These carry passphrases: keep no variables in the mutation cache.
  const validate = useMutation({
    gcTime: 0,
    mutationFn: ({ passphrase }: { passphrase: string }) =>
      validateImport(jobId as string, passphrase),
    onSuccess: refresh,
    onError: setActionError,
  });
  const apply = useMutation({
    gcTime: 0,
    mutationFn: (body: Parameters<typeof applyImport>[1]) =>
      applyImport(jobId as string, body),
    onSuccess: refresh,
    onError: setActionError,
  });
  const cancel = useMutation({
    mutationFn: () => cancelPortabilityJob(jobId as string),
    onSuccess: refresh,
    onError: setActionError,
  });

  function startOver() {
    setDismissedId(jobId);
    setPickedId(null);
    setActionError(null);
  }

  function body() {
    if (jobId === null) {
      if (jobs.isLoading) {
        return (
          <LoadingState
            title={t("loadingTitle")}
            description={t("loadingDescription")}
          />
        );
      }
      return (
        <ImportUploadStep
          resume={null}
          onUploaded={(id) => {
            setPickedId(id);
            void refresh();
          }}
        />
      );
    }
    if (view.isLoading) {
      return (
        <LoadingState
          title={t("loadingTitle")}
          description={t("loadingDescription")}
        />
      );
    }
    if (view.isError || !view.data) {
      return (
        <ErrorState
          title={t("errorTitle")}
          error={view.error}
          onRetry={() => void view.refetch()}
        />
      );
    }
    const { job, report, upload } = view.data;
    const step = importStep(job);

    if (step === "upload") {
      return (
        <div className="space-y-4">
          {upload?.complete ? (
            <ImportPassphraseForm
              pending={validate.isPending}
              onSubmit={async (values) => {
                await validate
                  .mutateAsync(values)
                  .catch(() => undefined)
                  .finally(() => validate.reset());
              }}
            />
          ) : (
            <ImportUploadStep
              resume={upload && upload.received > 0 ? upload : null}
              onUploaded={() => void refresh()}
            />
          )}
        </div>
      );
    }
    if (step === "validating" || step === "applying") {
      return (
        <div className="space-y-3" aria-live="polite">
          <p className="text-sm text-slate-700">
            {step === "validating" ? t("validatingNow") : t("applyingNow")}
            {job.stage
              ? ` (${ft(`stages.${stageKey(job.stage) ?? "unknown"}`)})`
              : ""}
          </p>
          <button
            type="button"
            disabled={cancel.isPending || job.cancel_requested_at !== null}
            onClick={() => cancel.mutate()}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:text-slate-400"
          >
            {job.cancel_requested_at !== null ? t("cancelling") : t("cancel")}
          </button>
        </div>
      );
    }
    if (step === "report") {
      return (
        <div className="space-y-5">
          {report ? <ImportReportView report={report} /> : null}
          {report?.ok ? (
            <ImportApplyForm
              pending={apply.isPending}
              onSubmit={async (request) => {
                await apply
                  .mutateAsync(request)
                  .catch(() => undefined)
                  .finally(() => apply.reset());
              }}
            />
          ) : (
            <ImportPassphraseForm
              pending={validate.isPending}
              onSubmit={async (values) => {
                await validate
                  .mutateAsync(values)
                  .catch(() => undefined)
                  .finally(() => validate.reset());
              }}
            />
          )}
          <button
            type="button"
            onClick={startOver}
            className="text-sm font-semibold text-slate-600 underline"
          >
            {t("startOver")}
          </button>
        </div>
      );
    }
    if (step === "done") {
      return (
        <div className="space-y-4">
          <p className="rounded-lg bg-emerald-50 px-3 py-2 text-sm font-semibold text-emerald-800">
            {t("done")}
          </p>
          {job.target_organization_id ? (
            <p className="text-sm text-slate-700">
              {t("targetOrganization", { id: job.target_organization_id })}
            </p>
          ) : null}
          <ImportChecklist followUps={report?.plan?.follow_ups ?? []} />
          <button
            type="button"
            onClick={startOver}
            className="text-sm font-semibold text-slate-600 underline"
          >
            {t("importAnother")}
          </button>
        </div>
      );
    }
    return (
      <div className="space-y-3">
        <p
          role="alert"
          className="rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-800"
        >
          {job.error_message
            ? ft(`errors.${jobFailureKey(job.error_message)}`)
            : t("failedGeneric")}
        </p>
        <button
          type="button"
          onClick={startOver}
          className="text-sm font-semibold text-slate-600 underline"
        >
          {t("startOver")}
        </button>
      </div>
    );
  }

  return (
    <section
      aria-labelledby="org-import-title"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <h2 id="org-import-title" className="text-lg font-bold text-slate-950">
        {t("title")}
      </h2>
      <p className="mt-1 text-sm text-slate-500">{t("description")}</p>
      <div className="mt-5 space-y-4">
        {actionError ? <PortabilityErrorAlert error={actionError} /> : null}
        {body()}
      </div>
    </section>
  );
}

/** Owners with import permission, and only while the operator enabled the import API. */
export function OrgImportWizard() {
  const probe = useQuery({
    queryKey: ENABLED_KEY,
    queryFn: probeImportApiEnabled,
    staleTime: 5 * 60_000,
    retry: false,
  });
  return (
    <PermissionGate permissions={IMPORT_PERMISSION}>
      {probe.isError ? (
        <ErrorState
          compact
          error={probe.error}
          onRetry={() => void probe.refetch()}
        />
      ) : probe.data ? (
        <WizardBody />
      ) : null}
    </PermissionGate>
  );
}
