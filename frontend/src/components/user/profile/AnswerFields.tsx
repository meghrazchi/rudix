"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { useFigures } from "@/components/admin/insights/use-figures";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field, useFieldControl } from "@/components/ui/Field";
import { FormSection } from "@/components/ui/FormSection";
import type { ProfileForm } from "@/components/user/profile/use-profile-form";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  settingsConfidenceBounds,
  settingsTopKBounds,
} from "@/lib/settings-preferences";

type SliderProps = {
  form: ProfileForm;
  name: "defaultTopK" | "confidenceThreshold";
  bounds: { min: number; max: number };
  value: string;
};

function Slider({ form, name, bounds, value }: SliderProps) {
  const field = useFieldControl();
  return (
    <div className="flex items-center gap-4">
      <input
        {...field}
        type="range"
        min={bounds.min}
        max={bounds.max}
        step={1}
        aria-valuetext={value}
        {...form.answers.register(name, { valueAsNumber: true })}
        className="app-focus accent-app-accent min-w-0 flex-1 cursor-pointer"
      />
      <output className="text-app-ink w-12 text-end text-sm font-medium tabular-nums">
        {value}
      </output>
    </div>
  );
}

function AnswerControls({ form }: { form: ProfileForm }) {
  const t = useTranslations("settings.profile");
  const { number, percent } = useFigures();
  const topK = form.answers.watch("defaultTopK");
  const confidence = form.answers.watch("confidenceThreshold");
  return (
    <>
      <Field label={t("topK.label")} hint={t("topK.hint")}>
        <Slider
          form={form}
          name="defaultTopK"
          bounds={settingsTopKBounds}
          value={number(topK)}
        />
      </Field>
      <Field
        label={t("confidence.label")}
        hint={
          confidence >= settingsConfidenceBounds.highTrustThreshold
            ? t("confidence.strict")
            : t("confidence.hint")
        }
      >
        <Slider
          form={form}
          name="confidenceThreshold"
          bounds={settingsConfidenceBounds}
          value={percent(confidence / 100)}
        />
      </Field>
      <Checkbox
        label={t("rerank.title")}
        description={t("rerank.description")}
        {...form.answers.register("rerankEnabled")}
      />
      <Checkbox
        label={t("expert.title")}
        description={t("expert.description")}
        {...form.answers.register("developerMode")}
      />
    </>
  );
}

const NOTIFICATIONS = [
  ["documentProcessing", "processingAlerts"],
  ["securityAlerts", "securityWarnings"],
  ["evaluationCompletion", "evalReports"],
] as const;

/** Defaults for answers, and what to be told about. */
export function AnswerSections({ form }: { form: ProfileForm }) {
  const t = useTranslations("settings.profile");
  const { preferences } = form;
  let answers: ReactNode = <AnswerControls form={form} />;
  if (preferences.isPending) {
    answers = <LoadingState compact title={t("loadingPreferences")} />;
  } else if (preferences.isError) {
    answers = (
      <ErrorState
        compact
        error={preferences.error}
        description={getApiErrorMessage(preferences.error)}
        onRetry={() => void preferences.refetch()}
      />
    );
  }
  return (
    <>
      <FormSection title={t("answers")} description={t("answersHint")}>
        {answers}
      </FormSection>
      {preferences.data ? (
        <FormSection title={t("notifications")}>
          {NOTIFICATIONS.map(([field, key]) => (
            <Checkbox
              key={field}
              label={t(`${key}.title`)}
              description={t(`${key}.description`)}
              {...form.answers.register(`notifications.${field}`)}
            />
          ))}
        </FormSection>
      ) : null}
    </>
  );
}
