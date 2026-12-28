import type { useTranslations } from "next-intl";

type GraphTranslator = ReturnType<typeof useTranslations<"graphExplorer">>;

export const ENTITY_TYPES = [
  "Entity",
  "Person",
  "Organization",
  "Customer",
  "Vendor",
  "Product",
  "Project",
  "Policy",
  "Contract",
  "Control",
  "Requirement",
  "Risk",
  "Ticket",
  "System",
  "Process",
  "Obligation",
];

export type GraphDirection = "both" | "out" | "in";

/** The type in the reader's language; types of the server's own stay as is. */
export function entityTypeLabel(
  type: string | null | undefined,
  t: GraphTranslator,
): string {
  const name = type?.trim() || "Entity";
  return ENTITY_TYPES.includes(name)
    ? t(`entityTypes.${name.toLowerCase()}` as never)
    : name;
}

export function formatConfidence(value: number | null | undefined): string {
  return value === null || value === undefined
    ? "-"
    : `${Math.round(value * 100)}%`;
}

/** A typed confidence as the API takes it: a number from 0 to 1. */
export function parseConfidence(value: string): number | undefined {
  const parsed = Number.parseFloat(value);
  return parsed >= 0 ? Math.min(parsed, 1) : undefined;
}

export function entityHref(entityId: string): string {
  return `/graph/entities/${encodeURIComponent(entityId)}`;
}
