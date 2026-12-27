"use client";

import { useId } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";
import { useForm, useWatch } from "react-hook-form";
import { z } from "zod";

import { Disclosure } from "@/components/admin/kit/Section";
import {
  readFrequency,
  toCron,
} from "@/components/evaluations/schedules/frequency";
import { weekdayName } from "@/components/evaluations/schedules/use-schedule-text";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { useQuestionSets } from "@/components/evaluations/shared/use-question-sets";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import type { SupportedLocale } from "@/i18n/routing";
import {
  createSchedule,
  updateSchedule,
  type Schedule,
} from "@/lib/api/evaluation-runs";

const KINDS = ["daily", "weekly", "custom"] as const;
const WEEK = [1, 2, 3, 4, 5, 6, 0];

const schema = z
  .object({
    setId: z.string().min(1, "required"),
    name: z.string().trim().max(120, "tooLong"),
    kind: z.enum(KINDS),
    time: z.string(),
    weekday: z.string(),
    cron: z.string().trim(),
    timezone: z.string(),
  })
  .superRefine((value, context) => {
    if (value.kind === "custom") {
      if (value.cron.split(/\s+/).length !== 5) {
        context.addIssue({ code: "custom", path: ["cron"], message: "cron" });
      }
    } else if (!/^\d{2}:\d{2}$/.test(value.time)) {
      context.addIssue({ code: "custom", path: ["time"], message: "required" });
    }
  });

type ScheduleForm = z.infer<typeof schema>;

/** Every zone this browser knows, with the one already chosen. */
function timeZones(current: string): string[] {
  return [...new Set([current, "UTC", ...Intl.supportedValuesOf("timeZone")])];
}

/** Plans checks of a set: which one, how often, at what time. */
export function ScheduleDialog({
  schedule,
  onClose,
}: {
  /** Left out for a new schedule. */
  schedule?: Schedule;
  onClose: () => void;
}) {
  const t = useTranslations("evaluations.schedules");
  const ui = useTranslations("ui");
  const locale = useLocale() as SupportedLocale;
  const formId = useId();
  const client = useQueryClient();
  const errorText = useErrorText();
  const sets = useQuestionSets();
  const start = readFrequency(schedule?.cron);
  const form = useForm<ScheduleForm>({
    resolver: zodResolver(schema),
    defaultValues: {
      setId: schedule?.evaluation_set_id ?? "",
      name: schedule?.name ?? "",
      kind: start.kind,
      time: start.time,
      weekday: String(start.weekday),
      cron: start.cron,
      timezone:
        schedule?.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone,
    },
  });
  const [kind, zone] = useWatch({
    control: form.control,
    name: ["kind", "timezone"],
  });
  const message = (name: keyof ScheduleForm) => {
    const key = form.formState.errors[name]?.message;
    return key ? t(`invalid.${key}`) : undefined;
  };
  const save = useMutation({
    mutationFn: (values: ScheduleForm) => {
      const set = sets.data?.items.find(
        (item) => item.evaluation_set_id === values.setId,
      );
      const payload = {
        name: values.name || (set?.name ?? t("title")).slice(0, 120),
        cron: toCron({ ...values, weekday: Number(values.weekday) }),
        timezone: values.timezone,
      };
      return schedule
        ? updateSchedule(schedule.schedule_id, payload)
        : createSchedule({
            ...payload,
            evaluation_set_id: values.setId,
            enabled: true,
          });
    },
    onSuccess: async () => {
      await client.invalidateQueries({
        queryKey: ["evaluations", "schedules"],
      });
      onClose();
    },
  });

  return (
    <Dialog
      open
      onClose={onClose}
      title={schedule ? t("editTitle") : t("newTitle")}
      footer={
        <>
          <Button onClick={onClose}>{ui("cancel")}</Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            loading={save.isPending}
            disabled={!sets.data}
          >
            {t("save")}
          </Button>
        </>
      }
    >
      <SectionState
        isLoading={sets.isLoading}
        error={sets.error}
        onRetry={() => void sets.refetch()}
      >
        <form
          id={formId}
          noValidate
          className="space-y-5"
          onSubmit={form.handleSubmit((values) => save.mutate(values))}
        >
          <Field label={t("set")} error={message("setId")}>
            <Select
              data-overlay-autofocus="true"
              disabled={schedule !== undefined}
              {...form.register("setId")}
            >
              <option value="">{t("choose")}</option>
              {sets.data?.items.map((set) => (
                <option
                  key={set.evaluation_set_id}
                  value={set.evaluation_set_id}
                >
                  {set.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t("howOften")}>
            <Select {...form.register("kind")}>
              {KINDS.map((value) => (
                <option key={value} value={value}>
                  {t(`kinds.${value}`)}
                </option>
              ))}
            </Select>
          </Field>
          {kind === "weekly" ? (
            <Field label={t("weekday")}>
              <Select {...form.register("weekday")}>
                {WEEK.map((day) => (
                  <option key={day} value={day}>
                    {weekdayName(day, locale)}
                  </option>
                ))}
              </Select>
            </Field>
          ) : null}
          {kind === "custom" ? (
            <Field
              label={t("cron")}
              hint={t("cronHint")}
              error={message("cron")}
            >
              <Input dir="ltr" {...form.register("cron")} />
            </Field>
          ) : (
            <Field
              label={t("time")}
              hint={t("timeHint", { zone })}
              error={message("time")}
            >
              <Input type="time" {...form.register("time")} />
            </Field>
          )}
          <Disclosure label={t("advanced")}>
            <div className="space-y-5">
              <Field
                label={t("name")}
                hint={t("nameHint")}
                error={message("name")}
              >
                <Input {...form.register("name")} />
              </Field>
              <Field label={t("timezone")}>
                <Select dir="ltr" {...form.register("timezone")}>
                  {timeZones(form.getValues("timezone")).map((value) => (
                    <option key={value} value={value}>
                      {value}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
          </Disclosure>
          {save.error ? (
            <p role="alert" className="text-app-danger">
              {errorText(save.error)}
            </p>
          ) : null}
        </form>
      </SectionState>
    </Dialog>
  );
}
