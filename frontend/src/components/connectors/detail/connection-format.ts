import type { StatusTextTone } from "@/components/documents/StatusText";
import type { SyncJob, SyncRun } from "@/lib/api/connector-sync";

export type SyncState =
  | "running"
  | "queued"
  | "disconnected"
  | "needsAttention"
  | "lastSyncFailed"
  | "paused"
  | "noSchedule"
  | "healthy";

const CREDENTIAL_PROBLEMS = ["error", "expired", "revoked"];
const DEFAULT_INTERVAL_MINUTES = 60;

export function isActiveRun(run: SyncRun): boolean {
  return run.status === "running" || run.status === "queued";
}

/** One word for the whole connection, the most pressing fact first. */
export function syncState({
  connectionStatus,
  credentialStatus,
  activeRun,
  latestRun,
  job,
}: {
  connectionStatus: string;
  credentialStatus: string | null;
  activeRun: SyncRun | undefined;
  latestRun: SyncRun | undefined;
  job: SyncJob | undefined;
}): SyncState {
  if (activeRun) return activeRun.status === "queued" ? "queued" : "running";
  if (connectionStatus === "revoked" || connectionStatus === "disabled") {
    return "disconnected";
  }
  if (
    connectionStatus === "error" ||
    CREDENTIAL_PROBLEMS.includes(credentialStatus ?? "")
  ) {
    return "needsAttention";
  }
  if (latestRun?.status === "failed") return "lastSyncFailed";
  if (job?.status === "paused") return "paused";
  return job ? "healthy" : "noSchedule";
}

export function syncStateTone(state: SyncState): StatusTextTone {
  if (state === "needsAttention" || state === "lastSyncFailed") {
    return "warning";
  }
  return state === "disconnected" ? "danger" : "neutral";
}

export function runTone(status: string): StatusTextTone {
  return status === "failed" ? "danger" : "neutral";
}

export function intervalMinutes(job: SyncJob): number {
  return job.schedule.interval_minutes ?? DEFAULT_INTERVAL_MINUTES;
}

/** The planned start of the next sync; null when nothing is planned. */
export function nextSyncAt(job: SyncJob | undefined): string | null {
  if (!job || job.status !== "active" || job.schedule.type !== "interval") {
    return null;
  }
  const from = new Date(job.last_run_at ?? job.created_at).getTime();
  return new Date(from + intervalMinutes(job) * 60_000).toISOString();
}

/** "45s" or "2m 5s"; a dash for a run that never started. */
export function formatDuration(run: SyncRun): string {
  if (!run.started_at) return "-";
  const end = run.completed_at ? new Date(run.completed_at) : new Date();
  const seconds = Math.round(
    (end.getTime() - new Date(run.started_at).getTime()) / 1000,
  );
  if (seconds < 60) return `${seconds}s`;
  return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}
