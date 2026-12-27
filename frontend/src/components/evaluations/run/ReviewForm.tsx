"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { z } from "zod";

import {
  isPercentText,
  JUDGE_METRICS,
} from "@/components/evaluations/shared/judge";
import { useMetricName } from "@/components/evaluations/shared/metrics";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { reviewItem } from "@/lib/api/evaluation-runs";

const schema = z.object({
  metric: z.enum(JUDGE_METRICS),
  score: z
    .string()
    .trim()
    .refine((value) => value !== "" && isPercentText(value), "score"),
  reason: z.string().trim().min(1, "required").max(500, "tooLong"),
});

type ReviewValues = z.infer<typeof schema>;

/** A person's score in place of the one of the AI judge, with the reason. */
export function ReviewForm({
  runId,
  itemId,
}: {
  runId: string;
  itemId: string;
}) {
  const t = useTranslations("evaluations.review");
  const metricName = useMetricName();
  const errorText = useErrorText();
  const client = useQueryClient();
  const form = useForm<ReviewValues>({
    resolver: zodResolver(schema),
    defaultValues: { metric: "faithfulness", score: "", reason: "" },
  });
  const message = (name: keyof ReviewValues) => {
    const key = form.formState.errors[name]?.message;
    return key ? t(`invalid.${key}`) : undefined;
  };
  const save = useMutation({
    mutationFn: (values: ReviewValues) =>
      reviewItem(runId, itemId, {
        ...values,
        score: Number(values.score) / 100,
      }),
    onSuccess: async () => {
      form.reset();
      await client.invalidateQueries({
        queryKey: ["evaluations", "run", runId],
      });
    },
  });

  return (
    <form
      noValidate
      aria-label={t("title")}
      className="space-y-4"
      onSubmit={form.handleSubmit((values) => save.mutate(values))}
    >
      <Field label={t("metric")}>
        <Select {...form.register("metric")}>
          {JUDGE_METRICS.map((metric) => (
            <option key={metric} value={metric}>
              {metricName(metric)}
            </option>
          ))}
        </Select>
      </Field>
      <Field label={t("score")} error={message("score")}>
        <Input inputMode="decimal" dir="ltr" {...form.register("score")} />
      </Field>
      <Field label={t("reason")} error={message("reason")}>
        <Input {...form.register("reason")} />
      </Field>
      {save.error ? (
        <p role="alert" className="text-app-danger">
          {errorText(save.error)}
        </p>
      ) : null}
      <div className="flex items-center gap-3">
        <Button type="submit" loading={save.isPending}>
          {t("save")}
        </Button>
        {save.isSuccess ? <span role="status">{t("saved")}</span> : null}
      </div>
    </form>
  );
}
