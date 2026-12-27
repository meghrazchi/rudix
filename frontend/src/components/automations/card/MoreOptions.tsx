"use client";

import { useTranslations } from "next-intl";
import { useFormContext, useWatch } from "react-hook-form";

import {
  DATE_KINDS,
  LANGUAGES,
  type CardForm,
} from "@/components/automations/card/card-schema";
import { useCardError } from "@/components/automations/card/use-card-error";
import { timeZones } from "@/components/evaluations/schedules/use-schedule-text";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";

/** Everything with a default that fits most people. */
export function MoreOptions({ costs }: { costs: boolean }) {
  const t = useTranslations("automations.card");
  const { control, register, getValues } = useFormContext<CardForm>();
  const [recipe, kind] = useWatch({ control, name: ["recipe", "kind"] });
  const message = useCardError();
  return (
    <div className="space-y-5">
      <Field label={t("name")} hint={t("adminNote")} error={message("name")}>
        <Input {...register("name")} />
      </Field>
      {recipe === "dates_ahead" ? (
        <fieldset className="space-y-2">
          <legend className="text-app-ink mb-1.5 font-medium">
            {t("dates")}
          </legend>
          {DATE_KINDS.map((value) => (
            <Checkbox
              key={value}
              value={value}
              label={t(`dateKinds.${value}`)}
              {...register("dates")}
            />
          ))}
          {message("dates") ? (
            <p role="alert" className="text-app-danger">
              {message("dates")}
            </p>
          ) : null}
        </fieldset>
      ) : null}
      <Checkbox
        label={t("email")}
        description={t("emailHint")}
        {...register("email")}
      />
      <Checkbox label={t("empty")} {...register("empty")} />
      {kind === "manual" || kind === "on_change" ? null : (
        <Field label={t("timezone")}>
          <Select dir="ltr" {...register("timezone")}>
            {timeZones(getValues("timezone")).map((zone) => (
              <option key={zone} value={zone}>
                {zone}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {costs ? (
        <Field label={t("language")}>
          <Select {...register("language")}>
            {LANGUAGES.map((value) => (
              <option key={value} value={value}>
                {t(`languages.${value}`)}
              </option>
            ))}
          </Select>
        </Field>
      ) : null}
      <Field label={t("ends")} hint={t("endsHint")} error={message("ends")}>
        <Input type="date" {...register("ends")} />
      </Field>
      {costs ? (
        <Field
          label={t("maxCost")}
          hint={t("maxCostHint")}
          error={message("maxCost")}
        >
          <Input
            type="number"
            dir="ltr"
            inputMode="decimal"
            min={0.01}
            max={100}
            step="any"
            {...register("maxCost")}
          />
        </Field>
      ) : null}
    </div>
  );
}
