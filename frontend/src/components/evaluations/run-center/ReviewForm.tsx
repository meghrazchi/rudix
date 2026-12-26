"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { reviewItem } from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";

import { ActionError, Field, inputClass, primaryClass } from "./ui";

export const JUDGE_METRICS = [
  "faithfulness",
  "correctness",
  "relevance",
] as const;

const schema = z.object({
  metric: z.enum(JUDGE_METRICS),
  score: z
    .string()
    .trim()
    .refine(
      (value) => value !== "" && Number(value) >= 0 && Number(value) <= 1,
      "score",
    ),
  reason: z.string().trim().min(1, "required").max(500, "tooLong"),
});

type ReviewValues = z.infer<typeof schema>;

export function ReviewForm({
  runId,
  itemId,
}: {
  runId: string;
  itemId: string;
}) {
  const t = useTranslations("evaluations.runCenter.review");
  const validation = useTranslations("evaluations.runCenter.start.validation");
  const client = useQueryClient();
  const form = useForm<ReviewValues>({
    resolver: zodResolver(schema),
    defaultValues: { metric: "faithfulness", score: "", reason: "" },
  });
  const errors = form.formState.errors;
  const message = (key: string | undefined) =>
    key ? validation(key) : undefined;
  const save = useMutation({
    mutationFn: (values: ReviewValues) =>
      reviewItem(runId, itemId, { ...values, score: Number(values.score) }),
    onSuccess: async () => {
      form.reset();
      await client.invalidateQueries({
        queryKey: queryKeys.evaluations.run(runId),
      });
    },
  });

  return (
    <form
      noValidate
      aria-label={t("title")}
      className="border-foreground/15 grid gap-2 border-t pt-2 sm:grid-cols-3"
      onSubmit={form.handleSubmit((values) => save.mutate(values))}
    >
      <Field label={t("metric")}>
        <select className={inputClass} {...form.register("metric")}>
          {JUDGE_METRICS.map((metric) => (
            <option key={metric} value={metric}>
              {metric}
            </option>
          ))}
        </select>
      </Field>
      <Field label={t("score")} error={message(errors.score?.message)}>
        <input
          type="number"
          step="0.1"
          className={inputClass}
          {...form.register("score")}
        />
      </Field>
      <Field label={t("reason")} error={message(errors.reason?.message)}>
        <input className={inputClass} {...form.register("reason")} />
      </Field>
      <div className="flex items-center gap-2 sm:col-span-3">
        <button
          type="submit"
          className={primaryClass}
          disabled={save.isPending}
        >
          {t("save")}
        </button>
        {save.isSuccess ? <span role="status">{t("saved")}</span> : null}
      </div>
      <div className="sm:col-span-3">
        <ActionError error={save.error} />
      </div>
    </form>
  );
}
