import { z } from "zod";

import type { PolicyDetector } from "@/lib/schemas/ai-security";
import { lines, wholeNumber } from "@/lib/schemas/protect-forms";

// The threshold fields of a detector follow the schema the backend sends, so a
// new number or switch needs a label only.

export type ThresholdKind =
  | "number"
  | "switch"
  | "confidence"
  | "topics"
  | "lines";
export type ThresholdField = {
  key: string;
  kind: ThresholdKind;
  min: number;
  max: number;
};
export type ThresholdValue = string | boolean | string[];

// These judge every event alone; their window has no effect.
const WITHOUT_WINDOW = new Set(["restricted_topic", "sensitive_output"]);

function kindOf(key: string, type: string | undefined): ThresholdKind {
  if (key === "topic_ids") return "topics";
  if (key === "min_confidence") return "confidence";
  if (type === "boolean") return "switch";
  if (type === "array") return "lines";
  return "number";
}

export function thresholdFields(detector: PolicyDetector): ThresholdField[] {
  return Object.entries(detector.threshold_schema.properties)
    .filter(
      ([key]) => key !== "window_minutes" || !WITHOUT_WINDOW.has(detector.key),
    )
    .map(([key, rule]) => ({
      key,
      kind: kindOf(key, rule.type),
      min: rule.minimum ?? 0,
      max: rule.maximum ?? Number.MAX_SAFE_INTEGER,
    }));
}

/** What the backend sent, as the form holds it. */
export function toFormValues(
  fields: ThresholdField[],
  stored: Record<string, unknown>,
): Record<string, ThresholdValue> {
  return Object.fromEntries(
    fields.map(({ key, kind }) => {
      const value = stored[key];
      if (kind === "switch") return [key, value === true];
      const items = Array.isArray(value) ? value.map(String) : [];
      if (kind === "topics") return [key, items];
      if (kind === "lines") return [key, items.join("\n")];
      return [key, String(value)];
    }),
  );
}

export function thresholdsSchema(fields: ThresholdField[]) {
  const rules = {
    number: (field: ThresholdField) => wholeNumber(field.min, field.max),
    switch: () => z.boolean(),
    confidence: () => z.enum(["medium", "high"]),
    topics: () => z.array(z.string()),
    lines: () => z.string(),
  };
  return z.object(
    Object.fromEntries(
      fields.map((field) => [field.key, rules[field.kind](field)]),
    ) as Record<string, z.ZodType<ThresholdValue, ThresholdValue>>,
  );
}

/** Only what differs from the default is stored, so the rest follows defaults. */
export function toThresholds(
  fields: ThresholdField[],
  values: Record<string, ThresholdValue>,
  defaults: Record<string, unknown>,
): Record<string, unknown> {
  const parsed = fields.map(({ key, kind }): [string, unknown] => {
    const value = values[key];
    if (kind === "number") return [key, Number(value)];
    if (kind === "lines") return [key, lines(String(value))];
    return [key, value];
  });
  return Object.fromEntries(
    parsed.filter(
      ([key, value]) => JSON.stringify(value) !== JSON.stringify(defaults[key]),
    ),
  );
}
