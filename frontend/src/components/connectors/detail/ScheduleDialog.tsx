"use client";

import { useState, type FormEvent } from "react";
import { useTranslations } from "next-intl";

import { intervalMinutes } from "@/components/connectors/detail/connection-format";
import {
  useFrequencyLabel,
  useIntervalLabel,
} from "@/components/connectors/detail/use-frequency-label";
import {
  OldScheduleKeptError,
  type ScheduleActions,
} from "@/components/connectors/detail/use-schedules";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import type { SyncJob } from "@/lib/api/connector-sync";
import { getApiErrorMessage } from "@/lib/api/errors";

/** 15 minutes, hour, 6 hours, 12 hours, day, week. */
const CHOICES = [15, 60, 360, 720, 1440, 10_080];
const DEFAULT_CHOICE = 1440;
const FORM_ID = "sync-schedule-form";

/** Adds a schedule, or changes the given one. */
export function ScheduleDialog({
  job,
  save,
  onSaved,
  onClose,
}: {
  job?: SyncJob;
  save: ScheduleActions["save"];
  onSaved: () => void;
  onClose: () => void;
}) {
  const t = useTranslations("connectors.detail.schedule");
  const tUi = useTranslations("ui");
  const intervalLabel = useIntervalLabel();
  const frequencyLabel = useFrequencyLabel();
  const current =
    job?.schedule.type === "interval" ? intervalMinutes(job) : DEFAULT_CHOICE;
  const [minutes, setMinutes] = useState(current);
  // A name that only repeats the frequency must not survive a change of it.
  const [name, setName] = useState(
    job && job.name !== frequencyLabel(job) ? job.name : "",
  );
  const choices = CHOICES.includes(current)
    ? CHOICES
    : [...CHOICES, current].sort((a, b) => a - b);

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate(
      {
        values: { name: name.trim() || intervalLabel(minutes), minutes },
        job,
      },
      {
        onSuccess: onSaved,
        // The new schedule exists: saving again would add a second one.
        onError: (error) => {
          if (error instanceof OldScheduleKeptError) onSaved();
        },
      },
    );
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title={t(job ? "changeTitle" : "addTitle")}
      description={t(job ? "changeDescription" : "addDescription")}
      footer={
        <>
          <Button onClick={onClose}>{tUi("cancel")}</Button>
          <Button
            type="submit"
            form={FORM_ID}
            variant="primary"
            loading={save.isPending}
          >
            {t(job ? "save" : "add")}
          </Button>
        </>
      }
    >
      <form id={FORM_ID} onSubmit={submit} className="space-y-5">
        <Field label={t("frequency")}>
          <Select
            data-overlay-autofocus="true"
            value={minutes}
            onChange={(event) => setMinutes(Number(event.target.value))}
          >
            {choices.map((choice) => (
              <option key={choice} value={choice}>
                {intervalLabel(choice)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("name")} hint={t("nameHint")}>
          <Input
            value={name}
            maxLength={255}
            onChange={(event) => setName(event.target.value)}
          />
        </Field>
        {save.error ? (
          <p role="alert" className="text-app-danger">
            {getApiErrorMessage(save.error)}
          </p>
        ) : null}
      </form>
    </Dialog>
  );
}
