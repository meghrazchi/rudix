"use client";

import { useId, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useRouter } from "next/navigation";
import { useForm, useWatch } from "react-hook-form";

import { CheckAdvanced } from "@/components/evaluations/check/CheckAdvanced";
import { CheckEstimate } from "@/components/evaluations/check/CheckEstimate";
import {
  checkDefaults,
  checkSchema,
  settingsKey,
  toRunOptions,
  type CheckForm,
} from "@/components/evaluations/check/check-schema";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { useQuestionSets } from "@/components/evaluations/shared/use-question-sets";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import { startRun } from "@/lib/api/evaluation-runs";
import { useDebouncedValue } from "@/lib/pagination/useDebouncedValue";
import { useFeatureFlags } from "@/lib/use-feature-flags";

/**
 * The one way to start a check: choose a set, read the estimate, start. The
 * settings are closed until asked for.
 */
export function CheckQualityDialog({
  setId = "",
  onClose,
}: {
  /** The set of the page that opened the dialog. */
  setId?: string;
  onClose: () => void;
}) {
  const t = useTranslations("evaluations.check");
  const ui = useTranslations("ui");
  const formId = useId();
  const router = useRouter();
  const client = useQueryClient();
  const errorText = useErrorText();
  const { flags, isLoading: flagsLoading } = useFeatureFlags();
  const engineV2 = flags.evaluation_run_engine_v2 === true;
  const [attempt] = useState(() => crypto.randomUUID());
  const sets = useQuestionSets();
  const form = useForm<CheckForm>({
    resolver: zodResolver(checkSchema),
    defaultValues: { ...checkDefaults, setId },
  });

  const optionsOf = (values: CheckForm) =>
    toRunOptions(values, {
      engineV2,
      draft:
        sets.data?.items.find((set) => set.evaluation_set_id === values.setId)
          ?.status === "draft",
    });
  // The estimate waits for a pause in typing and for valid settings.
  const values = useDebouncedValue(
    JSON.stringify(useWatch({ control: form.control })),
    600,
  );
  const settled = checkSchema.safeParse(JSON.parse(values));

  const start = useMutation({
    mutationFn: (checked: CheckForm) => {
      const options = optionsOf(checked);
      return startRun(
        checked.setId,
        options,
        `ui-${attempt}-${settingsKey(checked.setId, options)}`,
      );
    },
    onSuccess: (result) => {
      void client.invalidateQueries({ queryKey: ["evaluations", "runs"] });
      router.push(`/evaluations/runs/${result.evaluation_run_id}`);
    },
  });
  const failure = errorText(start.error);
  const isLoading = sets.isLoading || flagsLoading;

  return (
    <Dialog
      open
      onClose={onClose}
      title={t("title")}
      description={t("description")}
      footer={
        <>
          <Button onClick={onClose}>{ui("cancel")}</Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            loading={start.isPending}
            disabled={isLoading || sets.isError}
          >
            {t("start")}
          </Button>
        </>
      }
    >
      <SectionState
        isLoading={isLoading}
        error={sets.error}
        onRetry={() => void sets.refetch()}
      >
        <form
          id={formId}
          noValidate
          className="space-y-5"
          onSubmit={form.handleSubmit((checked) => start.mutate(checked))}
        >
          <Field
            label={t("set")}
            error={form.formState.errors.setId ? t("invalid.required") : null}
          >
            <Select
              data-overlay-autofocus="true"
              {...form.register("setId", {
                // A version of another set must not be sent.
                onChange: () => form.setValue("datasetVersion", ""),
              })}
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
          {settled.success ? (
            <CheckEstimate
              setId={settled.data.setId}
              options={optionsOf(settled.data)}
            />
          ) : null}
          <CheckAdvanced form={form} engineV2={engineV2} />
          {failure ? (
            <p role="alert" className="text-app-danger">
              {failure}
            </p>
          ) : null}
        </form>
      </SectionState>
    </Dialog>
  );
}
