import type { QualityGateThresholds } from "@/lib/api/quality-gates";

/** The limits people can set, and the unit they type them in. */
export const LIMITS = [
  { key: "retrieval_hit_rate_min", unit: "percent" },
  { key: "citation_accuracy_score_min", unit: "percent" },
  { key: "faithfulness_score_min", unit: "percent" },
  { key: "answer_relevance_score_min", unit: "percent" },
  { key: "not_found_rate_max", unit: "percent" },
  { key: "safety_pass_rate_min", unit: "percent" },
  { key: "latency_ms_p95_max", unit: "seconds" },
  { key: "cost_usd_per_question_max", unit: "usd" },
] as const satisfies readonly {
  key: keyof QualityGateThresholds;
  unit: string;
}[];

export type LimitKey = (typeof LIMITS)[number]["key"];
export type LimitTexts = Record<LimitKey, string>;

/** Allowed values as typed, per unit. */
export const RANGE = {
  percent: { min: 0, max: 100, step: 0.1 },
  seconds: { min: 0.1, max: 3600, step: 0.1 },
  usd: { min: 0.0001, max: 1000, step: 0.0001 },
} as const;

const FACTOR = { percent: 100, seconds: 0.001, usd: 1 } as const;

const clean = (value: number) => Number(value.toFixed(6));

export function limitTexts(thresholds: Record<string, unknown>): LimitTexts {
  return Object.fromEntries(
    LIMITS.map(({ key, unit }) => {
      const value = thresholds[key];
      return [
        key,
        typeof value === "number" ? String(clean(value * FACTOR[unit])) : "",
      ];
    }),
  ) as LimitTexts;
}

/** Limits the form does not show stay as they were. */
export function toThresholds(
  texts: LimitTexts,
  before: Record<string, unknown> = {},
): QualityGateThresholds {
  return {
    ...before,
    ...Object.fromEntries(
      LIMITS.map(({ key, unit }) => [
        key,
        texts[key].trim() ? clean(Number(texts[key]) / FACTOR[unit]) : null,
      ]),
    ),
  };
}

/** Every limit that is set, also the ones only the API can change. */
export function setLimits(
  thresholds: Record<string, unknown>,
): { key: string; value: number }[] {
  return Object.entries(thresholds).flatMap(([key, value]) =>
    typeof value === "number" ? [{ key, value }] : [],
  );
}
