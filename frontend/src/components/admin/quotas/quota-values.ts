import type { QuotaLimitConfig, QuotaType } from "@/lib/api/quotas";

const GIGABYTE = 1024 ** 3;

/** Storage is typed in gigabytes, everything else as it is counted. */
export function toInput(type: string, value: number | null | undefined) {
  if (value == null) return "";
  return String(
    type === "storage_bytes"
      ? Math.round((value / GIGABYTE) * 100) / 100
      : value,
  );
}

/** Empty means "no limit". */
export function fromInput(type: string, text: string): number | null {
  if (text.trim() === "") return null;
  const value = Number(text);
  return Math.round(type === "storage_bytes" ? value * GIGABYTE : value);
}

/** Share of the limit in use, null when nothing limits it. */
export function usedShare(item: {
  current_value: number;
  soft_limit: number | null;
  hard_limit: number | null;
}): number | null {
  const limit = item.hard_limit ?? item.soft_limit;
  return limit ? item.current_value / limit : null;
}

export type LimitChange = {
  type: QuotaType;
  config: QuotaLimitConfig;
  note: string | null;
};
