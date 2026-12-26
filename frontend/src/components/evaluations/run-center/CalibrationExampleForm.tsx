"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { addCalibrationExample } from "@/lib/api/evaluation-runs";

import { JUDGE_METRICS } from "./ReviewForm";
import { ActionError, Field, inputClass, Panel, primaryClass } from "./ui";

const optionalScore = z
  .string()
  .trim()
  .refine(
    (value) => value === "" || (Number(value) >= 0 && Number(value) <= 1),
    "score",
  );

const schema = z
  .object({
    question: z.string().trim().min(1, "required"),
    answer: z.string().trim().min(1, "required"),
    expected: z.string(),
    context: z.string(),
    faithfulness: optionalScore,
    correctness: optionalScore,
    relevance: optionalScore,
  })
  .refine((value) => JUDGE_METRICS.some((metric) => value[metric] !== ""), {
    path: ["faithfulness"],
    message: "oneScore",
  });

type ExampleValues = z.infer<typeof schema>;

export function CalibrationExampleForm({ onSaved }: { onSaved: () => void }) {
  const t = useTranslations("evaluations.runCenter.calibration");
  const validation = useTranslations("evaluations.runCenter.start.validation");
  const form = useForm<ExampleValues>({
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
  const errors = form.formState.errors;
  const message = (key: string | undefined) =>
    key ? validation(key) : undefined;
  const save = useMutation({
    mutationFn: (values: ExampleValues) =>
      addCalibrationExample({
        question: values.question,
        answer: values.answer,
        expected_answer: values.expected.trim() || null,
        // One passage per paragraph.
        context: values.context
          .split(/\n\s*\n/)
          .map((passage) => passage.trim())
          .filter(Boolean),
        human_scores: Object.fromEntries(
          JUDGE_METRICS.filter((metric) => values[metric] !== "").map(
            (metric) => [metric, Number(values[metric])],
          ),
        ),
      }),
    onSuccess: () => {
      form.reset();
      onSaved();
    },
  });
  const area = (
    name: "question" | "answer" | "expected" | "context",
    label: string,
  ) => (
    <Field label={label} error={message(errors[name]?.message)}>
      <textarea rows={3} className={inputClass} {...form.register(name)} />
    </Field>
  );

  return (
    <Panel title={t("add")}>
      <form
        noValidate
        aria-label={t("add")}
        className="grid gap-2 sm:grid-cols-2"
        onSubmit={form.handleSubmit((values) => save.mutate(values))}
      >
        {area("question", t("question"))}
        {area("answer", t("answer"))}
        {area("expected", t("expected"))}
        {area("context", t("context"))}
        <div className="grid gap-2 sm:col-span-2 sm:grid-cols-3">
          {JUDGE_METRICS.map((metric) => (
            <Field
              key={metric}
              label={metric}
              error={message(errors[metric]?.message)}
            >
              <input
                type="number"
                step="0.5"
                className={inputClass}
                {...form.register(metric)}
              />
            </Field>
          ))}
        </div>
        <div className="sm:col-span-2">
          <ActionError error={save.error} />
          <button
            type="submit"
            className={primaryClass}
            disabled={save.isPending}
          >
            {t("save")}
          </button>
        </div>
      </form>
    </Panel>
  );
}
