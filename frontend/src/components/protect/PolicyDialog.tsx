"use client";

import { useMemo, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm, useWatch } from "react-hook-form";

import { PolicyPreview } from "@/components/protect/PolicyPreview";
import { ThresholdInputs } from "@/components/protect/ThresholdInputs";
import {
  thresholdFields,
  thresholdsSchema,
  toFormValues,
  toThresholds,
  type ThresholdValue,
} from "@/components/protect/thresholds";
import { Field, FormActions, INPUT, Overlay } from "@/components/protect/ui";
import { saveAiPolicy } from "@/lib/api/ai-security";
import { protectKeys } from "@/lib/api/protect-keys";
import {
  POLICY_TARGETS,
  SEVERITIES,
  type AiPolicy,
  type PolicyDetector,
  type PolicyList,
} from "@/lib/schemas/ai-security";
import {
  policyFormSchema,
  type PolicyFormValues,
} from "@/lib/schemas/protect-forms";

export type PolicyForm = PolicyFormValues & {
  thresholds: Record<string, ThresholdValue>;
};

function initialValues(
  policy: AiPolicy | null,
  detector: PolicyDetector,
): PolicyForm {
  const fields = thresholdFields(detector);
  if (!policy) {
    return {
      name: "",
      enabled: true,
      severity: detector.default_severity ?? "medium",
      applies_to: "all",
      action: "record",
      thresholds: toFormValues(fields, detector.default_thresholds),
    };
  }
  const { name, enabled, severity, applies_to, action } = policy;
  return {
    name,
    enabled,
    severity,
    applies_to,
    action,
    thresholds: toFormValues(fields, policy.thresholds),
  };
}

function PolicyFormFields({
  policy,
  detector,
  onClose,
}: {
  policy: AiPolicy | null;
  detector: PolicyDetector;
  onClose: () => void;
}) {
  const t = useTranslations("protect");
  const queryClient = useQueryClient();
  const fields = useMemo(() => thresholdFields(detector), [detector]);
  const form = useForm<PolicyForm>({
    resolver: zodResolver(
      policyFormSchema.extend({ thresholds: thresholdsSchema(fields) }),
    ),
    defaultValues: initialValues(policy, detector),
  });
  const values = useWatch({ control: form.control }) as PolicyForm;
  const { errors } = form.formState;
  const save = useMutation({
    mutationFn: ({ thresholds, ...body }: PolicyForm) =>
      saveAiPolicy(policy ? { policy } : { detector: detector.key }, {
        ...body,
        thresholds: toThresholds(
          fields,
          thresholds,
          detector.default_thresholds,
        ),
      }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: protectKeys.policies,
      });
      onClose();
    },
  });
  // An action that is already set may stay, also when it is not offered now.
  const actions = policy
    ? [...new Set([...detector.actions, policy.action])]
    : detector.actions;

  return (
    <form
      className="space-y-4"
      noValidate
      onSubmit={form.handleSubmit((data) => save.mutate(data))}
    >
      <Field label={t("common.name")} error={errors.name?.message}>
        {(control) => (
          <input {...control} {...form.register("name")} className={INPUT} />
        )}
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t("issues.severity")}>
          {(control) => (
            <select
              {...control}
              {...form.register("severity")}
              className={INPUT}
            >
              {SEVERITIES.map((key) => (
                <option key={key} value={key}>
                  {t(`severity.${key}`)}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field label={t("policies.appliesTo")}>
          {(control) => (
            <select
              {...control}
              {...form.register("applies_to")}
              className={INPUT}
            >
              {POLICY_TARGETS.map((key) => (
                <option key={key} value={key}>
                  {t(`target.${key}`)}
                </option>
              ))}
            </select>
          )}
        </Field>
        <ThresholdInputs fields={fields} form={form} />
      </div>
      <Field
        label={t("policies.action")}
        hint={
          detector.actions.includes("block")
            ? undefined
            : t("policies.actionLimited")
        }
      >
        {(control) => (
          <select {...control} {...form.register("action")} className={INPUT}>
            {actions.map((key) => (
              <option key={key} value={key}>
                {t(`action.${key}`)}
              </option>
            ))}
          </select>
        )}
      </Field>
      <label className="flex items-center gap-2 text-sm font-semibold">
        <input type="checkbox" {...form.register("enabled")} />
        {t("policies.enabled")}
      </label>
      <PolicyPreview detector={detector.key} values={values} />
      <FormActions
        pending={save.isPending}
        error={save.error}
        onCancel={onClose}
      />
    </form>
  );
}

/** Create or change a detection policy. The detector of a policy never changes. */
export function PolicyDialog({
  policy,
  list,
  onClose,
}: {
  policy: AiPolicy | null;
  list: PolicyList;
  onClose: () => void;
}) {
  const t = useTranslations("protect");
  const available = list.detectors.filter((item) => item.available);
  const [key, setKey] = useState<string>(policy?.detector ?? available[0]?.key);
  const detector = available.find((item) => item.key === key);

  return (
    <Overlay
      title={policy ? t("policies.edit") : t("policies.create")}
      onClose={onClose}
    >
      <div className="space-y-4">
        <Field
          label={t("policies.detector")}
          hint={detector ? t(`detectorHelp.${detector.key}`) : undefined}
        >
          {(control) => (
            <select
              {...control}
              value={key}
              disabled={policy !== null}
              onChange={(event) => setKey(event.target.value)}
              className={INPUT}
            >
              {available.map((item) => (
                <option key={item.key} value={item.key}>
                  {t(`detector.${item.key}`)}
                </option>
              ))}
            </select>
          )}
        </Field>
        {detector ? (
          <PolicyFormFields
            key={detector.key}
            policy={policy}
            detector={detector}
            onClose={onClose}
          />
        ) : null}
      </div>
    </Overlay>
  );
}
