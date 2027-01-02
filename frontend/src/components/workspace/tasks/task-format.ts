import type { StatusTextTone } from "@/components/documents/StatusText";

export const POLL_INTERVAL_MS = 3_000;
/** A workflow step takes seconds, so the open task is read more often. */
export const WORKFLOW_POLL_INTERVAL_MS = 1_500;

const TERMINAL_STATUSES = new Set(["completed", "failed", "cancelled"]);

const STATUS_TONE: Record<string, StatusTextTone> = {
  failed: "danger",
  waiting_approval: "warning",
  pending: "warning",
  changes_requested: "warning",
  expired: "warning",
};

/** Only what needs attention gets a colour. */
export function taskStatusTone(status: string): StatusTextTone {
  return STATUS_TONE[status] ?? "neutral";
}

export function isTerminal(status: string): boolean {
  return TERMINAL_STATUSES.has(status);
}

export function formatDurationMs(ms: number): string {
  if (ms < 1000) return `${ms}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  const minutes = Math.floor(ms / 60_000);
  const seconds = Math.round((ms % 60_000) / 1000);
  return `${minutes}m ${seconds}s`;
}

/** Name and text of each field that has a value. */
export function objectEntries(
  value: Record<string, unknown> | null | undefined,
): [string, string][] {
  if (!value || typeof value !== "object") return [];
  return Object.entries(value)
    .filter(([, v]) => v !== null && v !== undefined)
    .map(([k, v]) => [
      k,
      typeof v === "object" ? JSON.stringify(v) : String(v),
    ]);
}
