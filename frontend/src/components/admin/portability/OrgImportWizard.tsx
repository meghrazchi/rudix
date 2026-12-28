"use client";

import { Button } from "@/components/ui/Button";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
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
          <p className="text-app-ink text-sm">
            {step === "validating" ? t("validatingNow") : t("applyingNow")}
            {job.stage
              ? ` (${ft(`stages.${stageKey(job.stage) ?? "unknown"}`)})`
              : ""}
          </p>
          <Button
            disabled={cancel.isPending || job.cancel_requested_at !== null}
            onClick={() => cancel.mutate()}
            size="sm"
          >
            {job.cancel_requested_at !== null ? t("cancelling") : t("cancel")}
          </Button>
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
          <Button onClick={startOver}>{t("startOver")}</Button>
        </div>
      );
    }
    if (step === "done") {
      return (
        <div className="space-y-4">
          <Notice tone="success">{t("done")}</Notice>
          {job.target_organization_id ? (
            <p className="text-app-ink text-sm">
              {t("targetOrganization", { id: job.target_organization_id })}
            </p>
          ) : null}
          <ImportChecklist followUps={report?.plan?.follow_ups ?? []} />
          <Button onClick={startOver}>{t("importAnother")}</Button>
        </div>
      );
    }
    return (
      <div className="space-y-3">
        <Notice tone="danger">
          {job.error_message
            ? ft(`errors.${jobFailureKey(job.error_message)}`)
            : t("failedGeneric")}
        </Notice>
        <Button onClick={startOver}>{t("startOver")}</Button>
      </div>
    );
  }

  return (
    <Section title={t("title")} description={t("description")}>
      <div className="space-y-4">
        {actionError ? <PortabilityErrorAlert error={actionError} /> : null}
        {body()}
      </div>
    </Section>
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
