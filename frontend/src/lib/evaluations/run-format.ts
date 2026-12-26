/** Small pure helpers of the run pages. */

const ACTIVE = new Set(["queued", "running", "cancelling"]);

export function isActiveRun(status: string | undefined): boolean {
  return status !== undefined && ACTIVE.has(status);
}

export function percent(done: number, total: number): number {
  return total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
}

export function score(value: unknown): string {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toFixed(3)
    : "-";
}

export function usd(value: number | null | undefined): string {
  return typeof value === "number" ? `$${value.toFixed(4)}` : "-";
}

export function shortId(value: string): string {
  return value.slice(0, 8);
}

export type JsonRecord = Record<string, unknown>;

export function record(value: unknown): JsonRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as JsonRecord)
    : {};
}

export function records(value: unknown): JsonRecord[] {
  return Array.isArray(value) ? value.map(record) : [];
}

export function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}
