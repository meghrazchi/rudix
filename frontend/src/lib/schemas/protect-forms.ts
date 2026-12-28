import { z } from "zod";

import {
  POLICY_ACTIONS,
  POLICY_TARGETS,
  SEVERITIES,
} from "@/lib/schemas/ai-security";
import { SCAN_ACTIONS, SCAN_SCOPES } from "@/lib/schemas/content-protection";

// Form values of the Protect area (1.9.0, R19-10). Messages are keys under
// `protect.validation`. List fields are textareas with one entry per line.

export const lines = (text: string): string[] => [
  ...new Set(
    text
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean),
  ),
];

const name = z.string().trim().min(1, "required").max(120, "tooLong");
/** A whole number in a text field. The limits come with the field. */
export const wholeNumber = (min: number, max: number) =>
  z.string().refine((value) => {
    const number = Number(value);
    return (
      value.trim() !== "" &&
      Number.isInteger(number) &&
      number >= min &&
      number <= max
    );
  }, "outOfRange");
const list = (min: number, max: number, shortest = 1, longest = 2000) =>
  z
    .string()
    .refine((value) => {
      const count = lines(value).length;
      return count >= min && count <= max;
    }, "listSize")
    .refine(
      (value) =>
        lines(value).every(
          (line) => line.length >= shortest && line.length <= longest,
        ),
      "entryLength",
    );

export const policyFormSchema = z.object({
  name,
  enabled: z.boolean(),
  severity: z.enum(SEVERITIES),
  applies_to: z.enum(POLICY_TARGETS),
  action: z.enum(POLICY_ACTIONS),
});
export type PolicyFormValues = z.infer<typeof policyFormSchema>;
export type PolicyBody = PolicyFormValues & {
  thresholds: Record<string, unknown>;
};

const detectorBase = {
  name,
  enabled: z.boolean(),
  blocks_answers: z.boolean(),
};
export const detectorFormSchema = z.discriminatedUnion("kind", [
  z.object({ ...detectorBase, kind: z.literal("builtin_pii") }),
  z.object({
    ...detectorBase,
    kind: z.literal("regex"),
    pattern: z.string().min(1, "required").max(2000, "tooLong"),
    ignore_case: z.boolean(),
    positive_examples: list(1, 20),
    negative_examples: list(1, 20),
  }),
  z.object({
    ...detectorBase,
    kind: z.literal("keywords"),
    terms: list(1, 200, 2, 100),
    min_count: wholeNumber(1, 1000),
    within_words: z.union([z.literal(""), wholeNumber(1, 200)]),
  }),
  z.object({
    ...detectorBase,
    kind: z.literal("topic"),
    description: z.string().trim().min(20, "tooShort").max(2000, "tooLong"),
    examples: list(3, 20, 20),
  }),
]);
export type DetectorFormValues = z.infer<typeof detectorFormSchema>;
export type DetectorBody = {
  kind: DetectorFormValues["kind"];
  name: string;
  enabled: boolean;
  blocks_answers: boolean;
  config: Record<string, unknown>;
};

export function detectorBody(values: DetectorFormValues): DetectorBody {
  const { kind, enabled } = values;
  const config = ((): Record<string, unknown> => {
    switch (values.kind) {
      case "regex":
        return {
          pattern: values.pattern,
          ignore_case: values.ignore_case,
          positive_examples: lines(values.positive_examples),
          negative_examples: lines(values.negative_examples),
        };
      case "keywords":
        return {
          terms: lines(values.terms),
          min_count: Number(values.min_count),
          within_words: values.within_words
            ? Number(values.within_words)
            : null,
        };
      case "topic":
        return {
          description: values.description.trim(),
          examples: lines(values.examples),
        };
      default:
        return {};
    }
  })();
  return {
    kind,
    name: values.name.trim(),
    enabled,
    blocks_answers: kind === "topic" && values.blocks_answers,
    config,
  };
}

export const scanPolicyFormSchema = z
  .object({
    name,
    enabled: z.boolean(),
    detector_ids: z.array(z.string()).min(1, "chooseOne"),
    scope: z.enum(SCAN_SCOPES),
    collection_ids: z.array(z.string()).max(200, "listSize"),
    source_ids: z.array(z.string()),
    action: z.enum(SCAN_ACTIONS),
    min_findings: wholeNumber(1, 100_000),
    min_confidence: z.enum(["medium", "high"]),
  })
  .refine(
    (value) => value.scope !== "collections" || value.collection_ids.length > 0,
    { path: ["collection_ids"], message: "chooseOne" },
  );
export type ScanPolicyFormValues = z.infer<typeof scanPolicyFormSchema>;
export type ScanPolicyBody = Omit<ScanPolicyFormValues, "min_findings"> & {
  min_findings: number;
};

export function scanPolicyBody(values: ScanPolicyFormValues): ScanPolicyBody {
  return {
    ...values,
    name: values.name.trim(),
    // The backend refuses ids that do not belong to the scope.
    collection_ids: values.scope === "collections" ? values.collection_ids : [],
    source_ids: values.scope === "connector_sources" ? values.source_ids : [],
    min_findings: Number(values.min_findings),
  };
}

export const scopeLabelFormSchema = z.object({
  scope_type: z
    .string()
    .trim()
    .regex(/^[a-z][a-z0-9_]{0,63}$/, "scopeType"),
  scope_value: z.string().trim().min(1, "required").max(255, "tooLong"),
  display_name: z.string().trim().min(1, "required").max(255, "tooLong"),
  is_active: z.boolean(),
  metadata_rules: z
    .array(
      z.object({
        field_id: z.string().min(1, "chooseOne"),
        match_value: z.string().trim().min(1, "required").max(255, "tooLong"),
      }),
    )
    .max(50, "listSize"),
});
export type ScopeLabelFormValues = z.infer<typeof scopeLabelFormSchema>;
export type ScopeLabelBody = Omit<ScopeLabelFormValues, "is_active">;

/** An empty field means the installation default. */
export const protectSettingsFormSchema = z.object({
  event_retention_days: z.union([z.literal(""), wholeNumber(7, 730)]),
  issue_retention_days: z.union([z.literal(""), wholeNumber(30, 3650)]),
  show_monitoring_notice: z.boolean(),
});
export type ProtectSettingsFormValues = z.infer<
  typeof protectSettingsFormSchema
>;
