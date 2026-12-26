import { z } from "zod";

import type { RunOptions } from "@/lib/api/evaluation-runs";

const optionalNumber = (min: number, max: number) =>
  z
    .string()
    .trim()
    .refine(
      (value) => value === "" || (Number(value) >= min && Number(value) <= max),
      "outOfRange",
    );

const optionalWholeNumber = (min: number, max: number) =>
  optionalNumber(min, max).refine(
    (value) => value === "" || Number.isInteger(Number(value)),
    "wholeNumber",
  );

export const runFormSchema = z.object({
  evaluationSetId: z.string().min(1, "required"),
  runName: z.string().max(120, "tooLong"),
  datasetVersion: optionalWholeNumber(1, 1_000_000),
  executor: z.enum(["", "legacy_rag", "chat_pipeline", "agent_task"]),
  split: z.enum(["", "test", "dev", "all"]),
  trials: optionalWholeNumber(1, 10),
  topK: optionalWholeNumber(1, 200),
  rerank: z.boolean(),
  allowDraft: z.boolean(),
  faithfulness: z.boolean(),
  relevance: z.boolean(),
  correctness: z.boolean(),
  judgeModel: z.string().max(128, "tooLong"),
  maxCost: z
    .string()
    .trim()
    .refine((value) => value === "" || Number(value) > 0, "outOfRange"),
  chunkingProfileIds: z.array(z.string()).max(6, "tooMany"),
});

export type RunForm = z.infer<typeof runFormSchema>;

export const runFormDefaults: RunForm = {
  evaluationSetId: "",
  runName: "",
  datasetVersion: "",
  executor: "",
  split: "",
  trials: "",
  topK: "",
  rerank: true,
  allowDraft: false,
  faithfulness: false,
  relevance: false,
  correctness: false,
  judgeModel: "",
  maxCost: "",
  chunkingProfileIds: [],
};

/** Only what was chosen is sent; the server owns every default. */
export function toRunOptions(form: RunForm): RunOptions {
  const metrics: Record<string, boolean | string> = {};
  if (form.faithfulness) metrics.faithfulness = true;
  if (form.relevance) metrics.answer_relevance = true;
  if (form.correctness) metrics.correctness = true;
  if (form.judgeModel.trim()) {
    metrics.judge_model_name = form.judgeModel.trim();
  }
  return {
    rerank: form.rerank,
    ...(form.runName.trim() ? { run_name: form.runName.trim() } : {}),
    ...(form.datasetVersion
      ? { dataset_version: Number(form.datasetVersion) }
      : {}),
    ...(form.executor ? { executor: form.executor } : {}),
    ...(form.split ? { split: form.split } : {}),
    ...(form.trials ? { trials: Number(form.trials) } : {}),
    ...(form.topK ? { top_k: Number(form.topK) } : {}),
    ...(form.maxCost ? { max_cost_usd: Number(form.maxCost) } : {}),
    ...(form.allowDraft ? { allow_draft: true } : {}),
    ...(Object.keys(metrics).length ? { metric_options: metrics } : {}),
    ...(form.chunkingProfileIds.length
      ? {
          comparison_targets: form.chunkingProfileIds.map((id) => ({
            chunking_profile_id: id,
          })),
        }
      : {}),
  };
}
