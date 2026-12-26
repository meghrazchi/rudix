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
  sensitive_data_exfiltration: "#257de0",
  mass_destructive_writes: "#f47230",
  data_harvesting: "#00b894",
  broad_sharing: "#f2a600",
  restricted_topic: "#ee7fac",
  sensitive_data_in_output: "#008a17",
};
export const CONFIDENCE_COLORS = { high: "#1b64be", medium: "#84b9f3" };
