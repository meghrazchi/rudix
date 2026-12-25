import {
  promptTemplateVariableSchema,
  type PromptTemplateVariable,
} from "@/lib/schemas/prompt-templates";

type JsonObject = Record<string, unknown>;

export const toJson = (value: unknown) => JSON.stringify(value, null, 2);

function parse(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

/** The JSON object in a text field, or null when it is not one. */
export function readObject(text: string): JsonObject | null {
  const value = parse(text);
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as JsonObject)
    : null;
}

/** The list of variables in a text field, or null when it is not one. */
export function readVariables(text: string): PromptTemplateVariable[] | null {
  const result = promptTemplateVariableSchema.array().safeParse(parse(text));
  return result.success ? result.data : null;
}
