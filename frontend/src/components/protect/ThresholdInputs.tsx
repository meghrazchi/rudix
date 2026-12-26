"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import type { UseFormReturn } from "react-hook-form";

import type { PolicyForm } from "@/components/protect/PolicyDialog";
import type { ThresholdField } from "@/components/protect/thresholds";
import { Field, INPUT } from "@/components/protect/ui";
import { listContentDetectors } from "@/lib/api/content-protection";
import { protectKeys } from "@/lib/api/protect-keys";

function Topics({ form }: { form: UseFormReturn<PolicyForm> }) {
  const t = useTranslations("protect");
  const { data, isPending } = useQuery({
    queryKey: protectKeys.detectors,
    queryFn: listContentDetectors,
  });
  const topics = (data ?? []).filter((item) => item.kind === "topic");
  return (
    <fieldset className="sm:col-span-2">
      <legend className="text-sm font-semibold">
        {t("threshold.topic_ids")}
      </legend>
      <p className="text-app-ink-muted text-xs">
        {topics.length > 0 || isPending
          ? t("policies.topicsHint")
          : t("policies.noTopics")}
      </p>
      {topics.map((topic) => (
        <label key={topic.id} className="mt-1 flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            value={topic.id}
            {...form.register("thresholds.topic_ids")}
          />
          {topic.name}
        </label>
      ))}
    </fieldset>
  );
}

export function ThresholdInputs({
  fields,
  form,
}: {
  fields: ThresholdField[];
  form: UseFormReturn<PolicyForm>;
}) {
  const t = useTranslations("protect");
  return fields.map(({ key, kind, min, max }) => {
    if (kind === "topics") return <Topics key={key} form={form} />;
    const register = form.register(`thresholds.${key}`);
    const label = t.has(`threshold.${key}`) ? t(`threshold.${key}`) : key;
    if (kind === "switch") {
      return (
        <label
          key={key}
          className="flex items-center gap-2 text-sm font-semibold sm:col-span-2"
        >
          <input type="checkbox" {...register} />
          {label}
        </label>
      );
    }
    return (
      <Field
        key={key}
        label={label}
        hint={
          kind === "number"
            ? t("policies.range", { min, max })
            : kind === "lines"
              ? t("policies.scopeTypesHint")
              : undefined
        }
        error={form.formState.errors.thresholds?.[key]?.message}
      >
        {(control) =>
          kind === "number" ? (
            <input
              {...control}
              {...register}
              inputMode="numeric"
              className={INPUT}
            />
          ) : kind === "lines" ? (
            <textarea {...control} {...register} rows={2} className={INPUT} />
          ) : (
            <select {...control} {...register} className={INPUT}>
              {(["medium", "high"] as const).map((level) => (
                <option key={level} value={level}>
                  {t(`confidence.${level}`)}
                </option>
              ))}
            </select>
          )
        }
      </Field>
    );
  });
}
