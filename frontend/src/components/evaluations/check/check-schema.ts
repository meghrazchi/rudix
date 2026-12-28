import { z } from "zod";

import type { RunOptions } from "@/lib/api/evaluation-runs";

const numberText = (min: number, max: number, whole = true) =>
  z
    .string()
    .trim()
    .refine((value) => {
      if (value === "") return true;
      const number = Number(value);
      return (
        number >= min && number <= max && (!whole || Number.isInteger(number))
      );
    }, "outOfRange");

export const checkSchema = z.object({
  setId: z.string().min(1, "required"),
  name: z.string().max(120, "tooLong"),
  modelName: z.string(),
  topK: numberText(1, 200),
  rerank: z.boolean(),
  documents: z
    .array(z.object({ id: z.string(), name: z.string() }))
    .max(50, "tooMany"),
  chunkingProfileIds: z.array(z.string()).max(6, "tooMany"),
  faithfulness: z.boolean(),
  relevance: z.boolean(),
  correctness: z.boolean(),
  judgeModel: z.string(),
  // Only with the newer run engine.
  datasetVersion: z.string(),
  executor: z.enum(["", "legacy_rag", "chat_pipeline", "agent_task"]),
  split: z.enum(["", "test", "dev", "all"]),
  trials: numberText(1, 10),
  maxCost: numberText(0.01, 100_000, false),
});

export type CheckForm = z.infer<typeof checkSchema>;

export const checkDefaults: CheckForm = {
  setId: "",
  name: "",
  modelName: "",
  topK: "",
  rerank: true,
  documents: [],
  chunkingProfileIds: [],
  faithfulness: false,
  relevance: false,
  correctness: false,
  judgeModel: "",
  datasetVersion: "",
  executor: "",
  split: "",
  trials: "",
  maxCost: "",
};

/**
 * Only what was chosen is sent; the server owns every default. The options of
 * the newer engine are left out while it is off, because it refuses them.
 */
export function toRunOptions(
  form: CheckForm,
  { engineV2, draft }: { engineV2: boolean; draft: boolean },
): RunOptions {
  const metrics: Record<string, boolean | string> = {};
  if (form.faithfulness) metrics.faithfulness = true;
  if (form.relevance) metrics.answer_relevance = true;
  if (engineV2 && form.correctness) metrics.correctness = true;
  if (Object.keys(metrics).length && form.judgeModel) {
    metrics.judge_model_name = form.judgeModel;
  }
  const options: RunOptions = {
    rerank: form.rerank,
    ...(form.name.trim() ? { run_name: form.name.trim() } : {}),
    ...(form.modelName ? { model_name: form.modelName } : {}),
    ...(form.topK ? { top_k: Number(form.topK) } : {}),
    ...(form.documents.length
      ? { selected_document_ids: form.documents.map((item) => item.id) }
      : {}),
    ...(form.chunkingProfileIds.length
      ? {
          comparison_targets: form.chunkingProfileIds.map((id) => ({
            chunking_profile_id: id,
          })),
        }
      : {}),
    ...(Object.keys(metrics).length ? { metric_options: metrics } : {}),
  };
  if (!engineV2) return options;
  return {
    ...options,
    ...(form.datasetVersion
      ? { dataset_version: Number(form.datasetVersion) }
      : {}),
    ...(form.executor ? { executor: form.executor } : {}),
    ...(form.split ? { split: form.split } : {}),
    ...(form.trials ? { trials: Number(form.trials) } : {}),
    ...(form.maxCost ? { max_cost_usd: Number(form.maxCost) } : {}),
    // Without it a set that was never published is refused.
    ...(draft ? { allow_draft: true } : {}),
  };
}

/** Short stable text of the settings: a repeated click starts one check. */
export function settingsKey(setId: string, options: RunOptions): string {
  const text = JSON.stringify([setId, options]);
  let result = 0;
  for (let index = 0; index < text.length; index += 1) {
    result = (result * 31 + text.charCodeAt(index)) >>> 0;
  }
  return result.toString(36);
}
