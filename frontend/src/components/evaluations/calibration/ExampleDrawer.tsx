"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import {
  isPercentText,
  JUDGE_METRICS,
} from "@/components/evaluations/shared/judge";
import { useMetricName } from "@/components/evaluations/shared/metrics";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { Field } from "@/components/ui/Field";
import { Input, Textarea } from "@/components/ui/Input";
import { addCalibrationExample } from "@/lib/api/evaluation-runs";

const scoreText = z.string().trim().refine(isPercentText, "score");

const schema = z
  .object({
    question: z.string().trim().min(1, "required"),
    answer: z.string().trim().min(1, "required"),
    expected: z.string().trim(),
    context: z.string(),
    faithfulness: scoreText,
    correctness: scoreText,
    relevance: scoreText,
  })
  .refine((value) => JUDGE_METRICS.some((metric) => value[metric] !== ""), {
    path: ["faithfulness"],
    message: "oneScore",
  });

type ExampleForm = z.infer<typeof schema>;

/** An answer with the scores a person gives it. */
export function ExampleDrawer({ onClose }: { onClose: () => void }) {
  const t = useTranslations("evaluations.calibration");
  const metricName = useMetricName();
  const errorText = useErrorText();
  const client = useQueryClient();
  const form = useForm<ExampleForm>({
    resolver: zodResolver(schema),
    defaultValues: {
      question: "",
      answer: "",
      expected: "",
      context: "",
      faithfulness: "",
      correctness: "",
      relevance: "",
    },
  });
  const message = (name: keyof ExampleForm) => {
    const key = form.formState.errors[name]?.message;
    return key ? t(`invalid.${key}`) : undefined;
  };
  const save = useMutation({
    mutationFn: (values: ExampleForm) =>
      addCalibrationExample({
        question: values.question,
        answer: values.answer,
        expected_answer: values.expected || null,
        // One passage per paragraph.
        context: values.context
          .split(/\n\s*\n/)
          .map((passage) => passage.trim())
          .filter(Boolean),
        human_scores: Object.fromEntries(
          JUDGE_METRICS.filter((metric) => values[metric] !== "").map(
            (metric) => [metric, Number(values[metric]) / 100],
          ),
        ),
      }),
    onSuccess: async () => {
      await client.invalidateQueries({
        queryKey: ["evaluations", "calibration"],
      });
      onClose();
    },
  });
  const area = (
    name: "question" | "answer" | "expected" | "context",
    hint?: string,
  ) => (
    <Field label={t(name)} hint={hint} error={message(name)}>
      <Textarea rows={3} dir="auto" {...form.register(name)} />
    </Field>
  );
  return (
    <FormDrawer
      title={t("add")}
      submitLabel={t("save")}
      canSubmit
      pending={save.isPending}
      error={errorText(save.error)}
      onSubmit={() => void form.handleSubmit((values) => save.mutate(values))()}
      onClose={onClose}
    >
      {area("question")}
      {area("answer")}
      {area("expected", t("optional"))}
      {area("context", t("contextHint"))}
      <p className="text-app-ink-muted">{t("scoresHint")}</p>
      {JUDGE_METRICS.map((metric) => (
        <Field
          key={metric}
          label={t("scoreOf", { name: metricName(metric) })}
          error={message(metric)}
        >
          <Input inputMode="decimal" dir="ltr" {...form.register(metric)} />
        </Field>
      ))}
    </FormDrawer>
  );
}
