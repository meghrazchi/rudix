"use client";

import { useState } from "react";
import { Plus } from "lucide-react";
import { useTranslations } from "next-intl";

import { ScheduleDialog } from "@/components/connectors/detail/ScheduleDialog";
import { ScheduleRow } from "@/components/connectors/detail/ScheduleRow";
import { useFrequencyLabel } from "@/components/connectors/detail/use-frequency-label";
import {
  OldScheduleKeptError,
  useScheduleActions,
} from "@/components/connectors/detail/use-schedules";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SectionState } from "@/components/ui/SectionState";
import type { SyncJob, SyncRun } from "@/lib/api/connector-sync";
import { getApiErrorMessage } from "@/lib/api/errors";

/** `job` missing: a new schedule. */
type Asked = { kind: "edit"; job?: SyncJob } | { kind: "remove"; job: SyncJob };

/** Removed schedules stay on the server and can be used again. */
function RemovedSchedules({
  jobs,
  isDisabled,
  onUse,
}: {
  jobs: SyncJob[];
  isDisabled: boolean;
  onUse: (job: SyncJob) => void;
}) {
  const t = useTranslations("connectors.detail.schedule");
  const frequencyLabel = useFrequencyLabel();
  return (
    <details className="mt-3 text-sm">
      <summary className="app-focus text-app-ink-muted w-fit cursor-pointer rounded">
        {t("removed", { count: jobs.length })}
      </summary>
      <ul className="mt-2 space-y-2">
        {jobs.map((job) => (
          <li key={job.id} className="flex flex-wrap items-center gap-3">
            <span className="text-app-ink-muted min-w-0 flex-1 break-words">
              {[...new Set([frequencyLabel(job), job.name])].join(", ")}
            </span>
            <Button size="sm" disabled={isDisabled} onClick={() => onUse(job)}>
              {t("useAgain")}
            </Button>
          </li>
        ))}
      </ul>
    </details>
  );
}

/** When the source syncs on its own: see, add, change, switch, remove. */
export function ScheduleSection({
  connectionId,
  jobs,
  runs,
  isLoading,
  error,
  onReload,
  isBlocked,
  isSyncing,
}: {
  connectionId: string;
  jobs: SyncJob[];
  runs: SyncRun[];
  isLoading: boolean;
  error: unknown;
  onReload: () => void;
  isBlocked: boolean;
  isSyncing: boolean;
}) {
  const t = useTranslations("connectors.detail.schedule");
  const { setStatus, save } = useScheduleActions(connectionId);
  const [asked, setAsked] = useState<Asked | null>(null);
  const current = jobs.filter((job) => job.status !== "disabled");
  const removed = jobs.filter((job) => job.status === "disabled");
  const close = () => setAsked(null);
  /** Opens or dismisses a dialog; errors of the last attempt go. */
  const ask = (next: Asked | null) => {
    setStatus.reset();
    save.reset();
    setAsked(next);
  };
  const actionError = setStatus.error ?? save.error;
  const addButton = (
    <Button
      size="sm"
      icon={<Plus aria-hidden="true" className="h-4 w-4" />}
      disabled={isBlocked}
      onClick={() => ask({ kind: "edit" })}
    >
      {t("add")}
    </Button>
  );

  return (
    <section aria-labelledby="sync-schedule-title">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2
            id="sync-schedule-title"
            className="text-app-ink text-base font-semibold"
          >
            {t("title")}
          </h2>
          {current.length > 0 ? (
            <p className="text-app-ink-subtle mt-0.5 text-sm">
              {t("timeZone", {
                zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
              })}
            </p>
          ) : null}
        </div>
        {current.length > 0 ? addButton : null}
      </div>
      {actionError && asked === null ? (
        <p role="alert" className="text-app-danger mb-3 text-sm">
          {actionError instanceof OldScheduleKeptError
            ? t("oldKept")
            : getApiErrorMessage(actionError)}
        </p>
      ) : null}
      <SectionState
        isLoading={isLoading}
        error={error}
        onRetry={onReload}
        isEmpty={current.length === 0}
        emptyTitle={t("emptyTitle")}
        emptyDescription={t("emptyDescription")}
        emptyAction={addButton}
      >
        <ul className="border-app-border divide-app-border divide-y rounded-lg border">
          {current.map((job) => (
            <ScheduleRow
              key={job.id}
              job={job}
              runs={runs}
              isPending={setStatus.isPending}
              isBlocked={isBlocked}
              isSyncing={isSyncing}
              onSwitch={(on) =>
                setStatus.mutate({
                  jobId: job.id,
                  status: on ? "active" : "paused",
                })
              }
              onChange={() => ask({ kind: "edit", job })}
              onRemove={() => ask({ kind: "remove", job })}
            />
          ))}
        </ul>
      </SectionState>
      {removed.length > 0 ? (
        <RemovedSchedules
          jobs={removed}
          isDisabled={isBlocked || setStatus.isPending}
          onUse={(job) => setStatus.mutate({ jobId: job.id, status: "active" })}
        />
      ) : null}
      {asked?.kind === "edit" ? (
        <ScheduleDialog
          job={asked.job}
          save={save}
          onSaved={close}
          onClose={() => ask(null)}
        />
      ) : null}
      {asked?.kind === "remove" ? (
        <ConfirmDialog
          open
          title={t("removeTitle")}
          description={t("removeDescription")}
          confirmLabel={t("remove")}
          pending={setStatus.isPending}
          error={setStatus.error ? getApiErrorMessage(setStatus.error) : null}
          onClose={() => ask(null)}
          onConfirm={() =>
            setStatus.mutate(
              { jobId: asked.job.id, status: "disabled" },
              { onSuccess: close },
            )
          }
        />
      ) : null}
    </section>
  );
}
