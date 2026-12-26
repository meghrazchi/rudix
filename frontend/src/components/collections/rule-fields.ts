import type {
  DynamicRuleSet,
  RuleCondition,
  RuleField,
  RuleOperator,
} from "@/lib/api/collections";

/** Operators and choices of a rule field; labels are in collections.rules. */
export type RuleFieldMeta = {
  operators: RuleOperator[];
  /** The values to choose from; null when the value is typed. */
  options: string[] | null;
};

const LIST_OPERATORS: RuleOperator[] = ["eq", "neq", "in", "not_in"];

export const RULE_FIELDS: Record<RuleField, RuleFieldMeta> = {
  file_type: { operators: LIST_OPERATORS, options: ["pdf", "txt", "docx"] },
  language: { operators: LIST_OPERATORS, options: ["en", "de", "es", "fr"] },
  status: {
    operators: LIST_OPERATORS,
    options: ["indexed", "processing", "uploaded", "failed"],
  },
  ingestion_source: {
    operators: ["eq", "neq"],
    options: ["upload", "connector"],
  },
  trust_status: {
    operators: LIST_OPERATORS,
    options: ["current", "verified", "draft", "stale", "deprecated", "expired"],
  },
  uploaded_by_user_id: { operators: ["eq", "neq"], options: null },
  tags: { operators: ["contains", "not_contains"], options: null },
};

export function isListOperator(operator: RuleOperator): boolean {
  return operator === "in" || operator === "not_in";
}

export function defaultCondition(): RuleCondition {
  return { field: "file_type", operator: "eq", value: "pdf" };
}

export function emptyRuleSet(): DynamicRuleSet {
  return { logic: "and", conditions: [defaultCondition()] };
}
