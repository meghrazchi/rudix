"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { useFormContext, useWatch } from "react-hook-form";

import { DAYS, type CardForm } from "@/components/automations/card/card-schema";
import { useCardError } from "@/components/automations/card/use-card-error";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";

/** The one thing this kind of automation needs to know, if any. */
export function WhatFields() {
  const t = useTranslations("automations.card");
  const { control, register, getValues } = useFormContext<CardForm>();
  const recipe = useWatch({ control, name: "recipe" });
  // A sentence may have asked for another number of days.
  const [asked] = useState(() => Number(getValues("days")));
  const message = useCardError();
  if (recipe === "repeat_question") {
    return (
      <Field label={t("question")} error={message("question")}>
        <Textarea
          rows={3}
          data-overlay-autofocus="true"
          {...register("question")}
        />
      </Field>
    );
  }
  if (recipe === "topic_watch") {
    return (
      <Field label={t("topic")} hint={t("topicHint")} error={message("topic")}>
        <Input data-overlay-autofocus="true" {...register("topic")} />
      </Field>
    );
  }
  if (recipe === "dates_ahead") {
    const days = [...new Set([...DAYS, asked])].sort(
      (one, other) => one - other,
    );
    return (
      <Field label={t("days")}>
        <Select data-overlay-autofocus="true" {...register("days")}>
          {days.map((count) => (
            <option key={count} value={count}>
              {t("daysBefore", { count })}
            </option>
          ))}
        </Select>
      </Field>
    );
  }
  return null;
}
