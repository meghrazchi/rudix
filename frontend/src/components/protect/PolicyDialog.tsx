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
import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Disclosure } from "@/components/admin/kit/Section";
import { useChangeError, useFieldError } from "@/components/protect/parts";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Drawer } from "@/components/ui/Overlay";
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

function PolicyEditor({
  policy,
  available,
  first,
  onClose,
}: {
  policy: AiPolicy | null;
  available: PolicyDetector[];
  first: PolicyDetector;
  onClose: () => void;
}) {
  const t = useTranslations("protect");
  const common = useTranslations("common");
  const changeError = useChangeError();
  const fieldError = useFieldError();
  const queryClient = useQueryClient();
  const [detector, setDetector] = useState(first);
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

  function chooseDetector(key: string) {
    const next = available.find((item) => item.key === key) as PolicyDetector;
    setDetector(next);
    form.reset({
      ...initialValues(null, next),
      name: form.getValues("name"),
    });
  }

  return (
    <FormDrawer
      title={policy ? t("policies.edit") : t("policies.create")}
      submitLabel={common("save")}
      canSubmit
      pending={save.isPending}
      error={changeError(save.error)}
      onSubmit={() => void form.handleSubmit((data) => save.mutate(data))()}
      onClose={onClose}
    >
      <Field label={t("common.name")} error={fieldError(errors.name?.message)}>
        <Input {...form.register("name")} />
      </Field>
      <Field
        label={t("policies.detector")}
        hint={t(`detectorHelp.${detector.key}`)}
      >
        <Select
          value={detector.key}
          disabled={policy !== null}
          onChange={(event) => chooseDetector(event.target.value)}
        >
          {available.map((item) => (
            <option key={item.key} value={item.key}>
              {t(`detector.${item.key}`)}
            </option>
          ))}
        </Select>
      </Field>
      <Field
        label={t("policies.action")}
        hint={
          detector.actions.includes("block")
            ? undefined
            : t("policies.actionLimited")
        }
      >
        <Select {...form.register("action")}>
          {actions.map((key) => (
            <option key={key} value={key}>
              {t(`action.${key}`)}
            </option>
          ))}
        </Select>
      </Field>
      <PolicyPreview detector={detector.key} values={values} />
      <Disclosure
        label={t("common.more")}
        defaultOpen={policy !== null || Boolean(errors.thresholds)}
      >
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={t("issues.severity")}>
              <Select {...form.register("severity")}>
                {SEVERITIES.map((key) => (
                  <option key={key} value={key}>
                    {t(`severity.${key}`)}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label={t("policies.appliesTo")}>
              <Select {...form.register("applies_to")}>
                {POLICY_TARGETS.map((key) => (
                  <option key={key} value={key}>
                    {t(`target.${key}`)}
                  </option>
                ))}
              </Select>
            </Field>
            <ThresholdInputs fields={fields} form={form} />
          </div>
          <Checkbox
            label={t("policies.enabled")}
            {...form.register("enabled")}
          />
        </div>
      </Disclosure>
    </FormDrawer>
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
  const t = useTranslations("protect.policies");
  const available = list.detectors.filter((item) => item.available);
  const first = policy
    ? available.find((item) => item.key === policy.detector)
    : available[0];
  if (!first) {
    return (
      <Drawer open title={t(policy ? "edit" : "create")} onClose={onClose}>
        <p>{t("unavailable")}</p>
      </Drawer>
    );
  }
  return (
    <PolicyEditor
      policy={policy}
      available={available}
      first={first}
      onClose={onClose}
    />
  );
}
