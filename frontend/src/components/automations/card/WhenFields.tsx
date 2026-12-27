"use client";

import { useLocale, useTranslations } from "next-intl";
import { useFormContext, useWatch } from "react-hook-form";

import {
  toSchedule,
  type CardForm,
} from "@/components/automations/card/card-schema";
import { useCardError } from "@/components/automations/card/use-card-error";
import {
  dayName,
  useScheduleText,
  WEEKDAYS,
} from "@/components/automations/shared/use-schedule-text";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import type { SupportedLocale } from "@/i18n/routing";

/** When to run, as people say it, with the whole sentence below. */
export function WhenFields({ kinds }: { kinds: readonly CardForm["kind"][] }) {
  const t = useTranslations("automations.card");
  const locale = useLocale() as SupportedLocale;
  const { control, register } = useFormContext<CardForm>();
  const form = useWatch({ control }) as CardForm;
  const message = useCardError();
  const scheduleText = useScheduleText();
  const { kind } = form;
  const schedule = toSchedule(form);
  const dated = kind !== "manual" && kind !== "on_change";
  return (
    <div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label={t("when")}>
          <Select {...register("kind")}>
            {kinds.map((value) => (
              <option key={value} value={value}>
                {t(`kinds.${value}`)}
              </option>
            ))}
          </Select>
        </Field>
        {kind === "weekly" || kind === "monthly_first" ? (
          <Field label={t("weekday")}>
            <Select {...register("weekday")}>
              {WEEKDAYS.map((day) => (
                <option key={day} value={day}>
                  {dayName(day, locale)}
                </option>
              ))}
            </Select>
          </Field>
        ) : null}
        {kind === "monthly" ? (
          <Field label={t("day")} error={message("day")}>
            <Input
              type="number"
              dir="ltr"
              min={1}
              max={28}
              {...register("day")}
            />
          </Field>
        ) : null}
        {kind === "on_change" ? (
          <Field label={t("atMost")}>
            <Select {...register("atMost")}>
              {(["hourly", "daily", "weekly"] as const).map((value) => (
                <option key={value} value={value}>
                  {t(`atMostKinds.${value}`)}
                </option>
              ))}
            </Select>
          </Field>
        ) : null}
        {dated ? (
          <Field label={t("time")} error={message("time")}>
            <Input type="time" {...register("time")} />
          </Field>
        ) : null}
      </div>
      <p className="text-app-ink-muted mt-2" aria-live="polite">
        {scheduleText(schedule)}
      </p>
    </div>
  );
}
