"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { Facts, Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { jobTone, useJobWords } from "@/components/admin/processing/jobWords";
import { Button } from "@/components/ui/Button";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import { getApiErrorMessage } from "@/lib/api/errors";
import { getFailedJob } from "@/lib/api/failed-jobs";
import { queryKeys } from "@/lib/api/query";

export type JobStep = "retry" | "cancel" | "resolve";

/** Steps the state of a job allows. */
export function stepsOf(job: {
  status: string;
  is_retryable: boolean;
}): JobStep[] {
  const steps: JobStep[] = [];
  if (job.status === "failed" && job.is_retryable) steps.push("retry");
  if (job.status !== "resolved") steps.push("resolve");
  if (job.status !== "resolved" && job.status !== "cancelled") {
    steps.push("cancel");
  }
  return steps;
}

/** Why a job failed, what was tried, and the next steps. */
export function JobDrawer({
  jobId,
  onStep,
  pendingStep,
  stepError,
  onClose,
}: {
  jobId: string;
  onStep: (step: JobStep) => void;
  pendingStep: JobStep | null;
  stepError: unknown;
  onClose: () => void;
}) {
  const t = useTranslations("adminFailedJobs");
  const word = useJobWords();
  const query = useQuery({
    queryKey: queryKeys.admin.failedJobDetail(jobId),
    queryFn: () => getFailedJob(jobId),
  });
  const job = query.data;
  return (
    <Drawer
      open
      onClose={onClose}
      title={job ? word("jobTypes", job.job_type) : t("drawer.title")}
      footer={
        job
          ? stepsOf(job).map((step) => (
              <Button
                key={step}
                variant={step === "retry" ? "primary" : "secondary"}
                loading={pendingStep === step}
                disabled={pendingStep !== null}
                onClick={() => onStep(step)}
              >
                {t(`steps.${step}`)}
              </Button>
            ))
          : undefined
      }
    >
      <SectionState
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
      >
        {job ? (
          <div className="space-y-6">
            {stepError ? (
              <Notice tone="danger">{getApiErrorMessage(stepError)}</Notice>
            ) : null}
            {job.is_retryable ? null : (
              <Notice tone="info">{t("notRepeatable")}</Notice>
            )}
            <Facts
              items={[
                {
                  label: t("fields.status"),
                  value: (
                    <StateText
                      tone={jobTone(job.status)}
                      label={word("statuses", job.status)}
                    />
                  ),
                },
                { label: t("fields.attempts"), value: job.attempt_count },
                {
                  label: t("fields.lastAttempted"),
                  value: <When value={job.last_attempted_at} />,
                },
                {
                  label: t("fields.created"),
                  value: <When value={job.created_at} />,
                },
                ...(job.resolved_at
                  ? [
                      {
                        label: t("fields.resolved"),
                        value: <When value={job.resolved_at} />,
                      },
                    ]
                  : []),
                { label: t("fields.errorCode"), value: job.error_code ?? "-" },
                { label: t("fields.taskName"), value: job.task_name },
                { label: t("fields.queue"), value: job.queue_name ?? "-" },
                ...(job.entity_type
                  ? [
                      {
                        label: t("fields.relatedEntity", {
                          type: job.entity_type,
                        }),
                        value: job.entity_id,
                      },
                    ]
                  : []),
              ]}
            />
            {job.error_message ? (
              <Section title={t("fields.errorMessage")}>
                <pre
                  dir="ltr"
                  className="border-app-border text-app-ink max-h-48 overflow-auto rounded-lg border p-3 text-[13px] whitespace-pre-wrap"
                >
                  {job.error_message}
                </pre>
              </Section>
            ) : null}
            {job.audit_log.length > 0 ? (
              <Section title={t("drawer.auditLog")}>
                <ul className="border-app-border border-t text-sm">
                  {job.audit_log.map((entry) => (
                    <li
                      key={entry.id}
                      className="border-app-border flex justify-between gap-4 border-b py-2"
                    >
                      <span className="text-app-ink min-w-0 break-words">
                        {word("auditActions", entry.action)}
                        {entry.note ? ` (${entry.note})` : null}
                      </span>
                      <span className="text-app-ink-subtle">
                        <When value={entry.created_at} />
                      </span>
                    </li>
                  ))}
                </ul>
              </Section>
            ) : null}
          </div>
        ) : null}
      </SectionState>
    </Drawer>
  );
}
