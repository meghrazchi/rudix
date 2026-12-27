"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import type { UseFormReturn } from "react-hook-form";

import type { PolicyForm } from "@/components/protect/PolicyDialog";
import type { ThresholdField } from "@/components/protect/thresholds";
import { useFieldError } from "@/components/protect/parts";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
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
    <fieldset className="space-y-2 sm:col-span-2">
      <legend className="text-app-ink text-sm font-medium">
        {t("threshold.topic_ids")}
      </legend>
      <p className="text-app-ink-subtle text-sm">
        {topics.length > 0 || isPending
          ? t("policies.topicsHint")
          : t("policies.noTopics")}
      </p>
      {topics.map((topic) => (
        <Checkbox
          key={topic.id}
          label={topic.name}
          value={topic.id}
          {...form.register("thresholds.topic_ids")}
        />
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
  const fieldError = useFieldError();
  return fields.map(({ key, kind, min, max }) => {
    if (kind === "topics") return <Topics key={key} form={form} />;
    const register = form.register(`thresholds.${key}`);
    const label = t.has(`threshold.${key}`) ? t(`threshold.${key}`) : key;
    if (kind === "switch") {
      return (
        <div key={key} className="sm:col-span-2">
          <Checkbox label={label} {...register} />
        </div>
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
        error={fieldError(form.formState.errors.thresholds?.[key]?.message)}
      >
        {kind === "number" ? (
          <Input {...register} inputMode="numeric" />
        ) : kind === "lines" ? (
          <Textarea {...register} rows={2} />
        ) : (
          <Select {...register}>
            {(["medium", "high"] as const).map((level) => (
              <option key={level} value={level}>
                {t(`confidence.${level}`)}
              </option>
            ))}
          </Select>
        )}
      </Field>
    );
  });
}
