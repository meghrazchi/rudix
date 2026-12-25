"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { z } from "zod";

import {
  createSchedule,
  updateSchedule,
  type Schedule,
} from "@/lib/api/evaluation-runs";

import {
  ActionError,
  buttonClass,
  Field,
  inputClass,
  Panel,
  primaryClass,
} from "./ui";

const schema = z.object({
  evaluationSetId: z.string().min(1, "required"),
  name: z.string().trim().min(1, "required").max(120, "tooLong"),
  cron: z
    .string()
    .trim()
    .refine((value) => value.split(/\s+/).length === 5, "cron"),
  timezone: z.string().trim().min(1, "required").max(64, "tooLong"),
});

type ScheduleValues = z.infer<typeof schema>;

export function ScheduleForm({
  schedule,
  datasets,
  onDone,
}: {
  schedule: Schedule | null;
  datasets: { evaluation_set_id: string; name: string }[];
  onDone: () => void;
}) {
  const t = useTranslations("evaluations.runCenter.schedules");
  const validation = useTranslations("evaluations.runCenter.start.validation");
  const form = useForm<ScheduleValues>({
    resolver: zodResolver(schema),
    defaultValues: {
      evaluationSetId: schedule?.evaluation_set_id ?? "",
      name: schedule?.name ?? "",
      cron: schedule?.cron ?? "0 3 * * *",
      timezone: schedule?.timezone ?? "UTC",
    },
  });
  const errors = form.formState.errors;
  const message = (key: string | undefined) =>
    key ? validation(key) : undefined;
  const save = useMutation({
    mutationFn: ({ evaluationSetId, ...values }: ScheduleValues) =>
      schedule
        ? updateSchedule(schedule.schedule_id, values)
        : createSchedule({
            ...values,
            evaluation_set_id: evaluationSetId,
            enabled: true,
          }),
    onSuccess: () => {
      form.reset();
      onDone();
    },
  });
  const title = schedule ? t("editTitle") : t("add");
  const input = (name: "name" | "cron" | "timezone") => (
    <Field label={t(name)} error={message(errors[name]?.message)}>
      <input className={inputClass} {...form.register(name)} />
    </Field>
  );

  return (
    <Panel title={title}>
      <form
        noValidate
        aria-label={title}
        className="grid gap-2 sm:grid-cols-4"
        onSubmit={form.handleSubmit((values) => save.mutate(values))}
      >
        <Field
          label={t("dataset")}
          error={message(errors.evaluationSetId?.message)}
        >
          <select
            className={inputClass}
            disabled={schedule !== null}
            {...form.register("evaluationSetId")}
          >
            <option value="">{t("choose")}</option>
            {datasets.map((item) => (
              <option
                key={item.evaluation_set_id}
                value={item.evaluation_set_id}
              >
                {item.name}
              </option>
            ))}
          </select>
        </Field>
        {input("name")}
        {input("cron")}
        {input("timezone")}
        <div className="flex gap-2 sm:col-span-4">
          <button
            type="submit"
            className={primaryClass}
            disabled={save.isPending}
          >
            {t("save")}
          </button>
          {schedule ? (
            <button type="button" className={buttonClass} onClick={onDone}>
              {t("cancel")}
            </button>
          ) : null}
        </div>
        <div className="sm:col-span-4">
          <ActionError error={save.error} />
        </div>
      </form>
    </Panel>
  );
}
