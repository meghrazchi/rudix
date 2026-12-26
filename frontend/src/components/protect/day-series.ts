import type { ThreatType } from "@/lib/schemas/ai-security";

export type DaySeries = { key: string; label: string; color: string };
/** `values` is null for a day that was not watched. */
export type DayValues = {
  day: string;
  values: Record<string, number> | null;
};

// A colour belongs to its threat type, whatever else is on the chart. The order
// was checked for colour blindness; the legend and the table name every series.
export const THREAT_COLORS: Record<ThreatType, string> = {
  sensitive_data_exfiltration: "var(--app-threat-1)",
  mass_destructive_writes: "var(--app-threat-2)",
  data_harvesting: "var(--app-threat-3)",
  broad_sharing: "var(--app-threat-4)",
  restricted_topic: "var(--app-threat-5)",
  sensitive_data_in_output: "var(--app-threat-6)",
};
export const CONFIDENCE_COLORS = {
  high: "var(--app-confidence-high)",
  medium: "var(--app-confidence-medium)",
};
