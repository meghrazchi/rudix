import type { StatusTextTone } from "@/components/documents/StatusText";
import type { SyncJob, SyncRun } from "@/lib/api/connector-sync";

export type SyncState =
  | "running"
  | "queued"
  | "waiting"
  | "disconnected"
  | "needsAttention"
  | "lastSyncFailed"
  | "paused"
  | "noSchedule"
  | "healthy";

/** The source, another sync or a planned time holds these up, not a free worker. */
const WAITING_STATES = [
  "waiting_for_other_syncs",
  "waiting_for_source",
  "retrying",
  "confirming",
];
const CREDENTIAL_PROBLEMS = ["error", "expired", "revoked"];
const DEFAULT_INTERVAL_MINUTES = 60;
/** The server keeps every interval between 5 minutes and one week. */
const MIN_INTERVAL_MINUTES = 5;
const MAX_INTERVAL_MINUTES = 10_080;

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
  if (activeRun) {
    if (WAITING_STATES.includes(activeRun.progress?.state ?? "")) {
      return "waiting";
    }
    return activeRun.status === "queued" ? "queued" : "running";
  }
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
  const minutes = job.schedule.interval_minutes ?? DEFAULT_INTERVAL_MINUTES;
  return Math.min(
    Math.max(minutes, MIN_INTERVAL_MINUTES),
    MAX_INTERVAL_MINUTES,
  );
}

/**
 * The planned start of the next sync; null when nothing is planned. The server
 * counts from the last scheduled start, a sync by hand does not move it. A
 * schedule that never ran is due at once.
 */
export function nextSyncAt(job: SyncJob, runs: SyncRun[]): string | null {
  if (job.status !== "active" || job.schedule.type !== "interval") return null;
  const lastScheduled = runs.find(
    (run) => run.sync_job_id === job.id && run.trigger_type === "scheduled",
  );
  const from = lastScheduled?.created_at ?? job.last_run_at;
  if (!from) return job.created_at;
  return new Date(
    new Date(from).getTime() + intervalMinutes(job) * 60_000,
  ).toISOString();
}

/** The first planned sync of all schedules. */
export function firstSyncAt(jobs: SyncJob[], runs: SyncRun[]): string | null {
  const planned = jobs
    .map((job) => nextSyncAt(job, runs))
    .filter((at) => at !== null)
    .sort((a, b) => new Date(a).getTime() - new Date(b).getTime());
  return planned[0] ?? null;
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
