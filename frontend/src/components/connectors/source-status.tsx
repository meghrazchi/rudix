import type { ConnectorConnectionSummary } from "@/lib/api/connectors";

export type SourceStatus = "ready" | "attention" | "paused";

/** State of a connection in the three words people need. */
export function sourceStatus(
  source: Pick<ConnectorConnectionSummary, "status" | "error_message">,
): SourceStatus {
  if (source.status === "disabled") return "paused";
  return source.status === "active" && !source.error_message
    ? "ready"
    : "attention";
}

export const SOURCE_TONE = {
  ready: "success",
  attention: "warning",
  paused: "neutral",
} as const;

export const SOURCE_DOT_CLASS: Record<SourceStatus, string> = {
  ready: "bg-app-success",
  attention: "bg-app-warning",
  paused: "bg-app-border-control",
};

/** Neutral provider mark: the initial of the provider's name. */
export function SourceMark({ name }: { name: string }) {
  return (
    <span
      aria-hidden="true"
      className="bg-app-muted text-app-ink inline-flex h-5 w-5 shrink-0 items-center justify-center rounded text-[11px] font-semibold"
    >
      {name.trim().charAt(0).toUpperCase()}
    </span>
  );
}
