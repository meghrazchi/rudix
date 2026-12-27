"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { NumberField, readNumber } from "@/components/admin/kit/NumberField";
import {
  LIMITS,
  limitTexts,
  RANGE,
  toThresholds,
  type LimitTexts,
} from "@/components/evaluations/pass-marks/thresholds";
import { useMetricName } from "@/components/evaluations/shared/metrics";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import {
  createQualityGate,
  updateQualityGate,
  type QualityGateResponse,
} from "@/lib/api/quality-gates";
import { queryKeys } from "@/lib/api/query";

/** Name and limits; an empty limit is not checked. */
export function PassMarkForm({
  mark,
  onClose,
}: {
  /** Left out for a new one. */
  mark?: QualityGateResponse;
  onClose: () => void;
}) {
  const t = useTranslations("evaluations.passMarks");
  const metricName = useMetricName();
  const errorText = useErrorText();
  const client = useQueryClient();
  const [name, setName] = useState(mark?.name ?? "");
  const [texts, setTexts] = useState<LimitTexts>(() =>
    limitTexts(mark?.thresholds ?? {}),
  );
  const save = useMutation({
    mutationFn: () => {
      const payload = {
        name: name.trim(),
        thresholds: toThresholds(texts, mark?.thresholds),
      };
      return mark
        ? updateQualityGate(mark.quality_gate_id, payload)
        : createQualityGate(payload);
    },
    onSuccess: async () => {
      await client.invalidateQueries({
        queryKey: queryKeys.evaluations.passMarks("list"),
      });
      onClose();
    },
  });
  const read = LIMITS.map(({ key, unit }) =>
    readNumber(texts[key], RANGE[unit]),
  );
  const canSubmit =
    name.trim() !== "" &&
    read.every((value) => value !== undefined) &&
    read.some((value) => value !== null);
  return (
    <FormDrawer
      title={mark ? t("editTitle") : t("newTitle")}
      submitLabel={t("save")}
      canSubmit={canSubmit}
      pending={save.isPending}
      error={errorText(save.error)}
      onSubmit={() => save.mutate()}
      onClose={onClose}
    >
      <Field label={t("name")}>
        <Input
          data-overlay-autofocus="true"
          maxLength={255}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
      </Field>
      <p className="text-app-ink-muted">{t("limitsHint")}</p>
      {LIMITS.map(({ key, unit }) => (
        <NumberField
          key={key}
          {...RANGE[unit]}
          label={t(key.endsWith("_max") ? "maxOf" : "minOf", {
            name: metricName(key),
            unit: t(`units.${unit}`),
          })}
          value={texts[key]}
          onChange={(value) => setTexts({ ...texts, [key]: value })}
        />
      ))}
    </FormDrawer>
  );
}
