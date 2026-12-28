import {
  type ProviderConfigSchemaField,
  type ProviderSummary,
} from "@/lib/api/connector-providers";

export function buildConfigFieldState(
  schema: ProviderSummary["config_schema"],
  existingValues?: Record<string, unknown>,
): Record<string, string | boolean> {
  const fields = schema.properties ?? {};
  const next: Record<string, string | boolean> = {};

  for (const [name, field] of Object.entries(fields)) {
    const current = existingValues?.[name];
    next[name] = normalizeFieldValue(field, current);
  }

  return next;
}

export function normalizeFieldValue(
  field: ProviderConfigSchemaField,
  value: unknown,
): string | boolean {
  if (field.type === "boolean") {
    return Boolean(value);
  }
  if (field.type === "array") {
    if (Array.isArray(value)) {
      return value
        .map((item) => String(item).trim())
        .filter(Boolean)
        .join(", ");
    }
    return typeof value === "string" ? value : "";
  }
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return "";
}

export function toStringArray(
  value: string | boolean,
  uppercase = false,
): string[] {
  if (typeof value === "boolean") {
    return value ? ["true"] : [];
  }
  return value
    .split(",")
    .map((item) => item.trim())
    .map((item) => (uppercase ? item.toUpperCase() : item))
    .filter((item) => item.length > 0);
}

export function fieldLabel(
  name: string,
  field: ProviderConfigSchemaField,
): string {
  return field.title ?? name.replace(/_/g, " ");
}

/** IDs are pasted from web addresses; a part of the address is no ID. */
function isIdList(name: string): boolean {
  return name === "folder_ids" || name === "drive_ids";
}

export function validateConfigField(
  name: string,
  field: ProviderConfigSchemaField,
  rawValue: string | boolean,
  required: boolean,
): "required" | "url" | "id" | "number" | "range" | null {
  if (field.type === "boolean") {
    return null;
  }

  const value = typeof rawValue === "string" ? rawValue.trim() : "";
  const isNumber = field.type === "integer" || field.type === "number";
  if (!value && (required || isNumber)) {
    return "required";
  }
  if (!value) {
    return null;
  }
  if (isNumber) {
    const number = Number(value);
    if (
      Number.isNaN(number) ||
      (field.type === "integer" && !Number.isInteger(number))
    ) {
      return "number";
    }
    const { minimum = -Infinity, maximum = Infinity } = field;
    return number < minimum || number > maximum ? "range" : null;
  }
  if (field.format === "uri" && !/^https?:\/\/.+/i.test(value)) {
    return "url";
  }
  if (isIdList(name) && toStringArray(value).some((id) => /[\s/]/.test(id))) {
    return "id";
  }
  return null;
}

export function parseConfigValue(
  name: string,
  field: ProviderConfigSchemaField,
  value: string | boolean,
): unknown {
  if (field.type === "boolean") {
    return Boolean(value);
  }
  if (field.type === "array") {
    return toStringArray(value, ["project_keys", "space_keys"].includes(name));
  }
  if (field.type === "integer") {
    const parsed = Number.parseInt(String(value).trim(), 10);
    return Number.isFinite(parsed) ? parsed : null;
  }
  if (field.type === "number") {
    const parsed = Number.parseFloat(String(value).trim());
    return Number.isFinite(parsed) ? parsed : null;
  }
  return String(value).trim();
}

export function buildProviderConfig(
  schema: ProviderSummary["config_schema"],
  values: Record<string, string | boolean>,
): Record<string, unknown> {
  const fields = schema.properties ?? {};
  const payload: Record<string, unknown> = {};

  for (const [name, field] of Object.entries(fields)) {
    const value = values[name];
    if (value === undefined) {
      continue;
    }
    payload[name] = parseConfigValue(name, field, value);
  }

  return payload;
}
