import { isApiClientError } from "@/lib/api/errors";

// Maps a failed change to a key under `protect.errors`.
const BY_CODE: Record<string, string> = {
  policy_changed: "changed",
  detector_changed: "changed",
  settings_changed: "changed",
  scope_labels_changed: "changed",
  finding_remediated: "changed",
  issue_superseded: "superseded",
  policy_exists: "exists",
  detector_exists: "exists",
  data_scope_exists: "exists",
  policy_limit: "limit",
  detector_limit: "limit",
  data_scope_limit: "limit",
  note_limit: "limit",
  too_many_labels: "limit",
  rescan_running: "rescanRunning",
  data_scan_disabled: "scanDisabled",
  action_unavailable: "actionUnavailable",
  assignee_not_found: "assigneeNotFound",
};
const BY_STATUS: Record<number, string> = {
  0: "network",
  403: "forbidden",
  404: "notFound",
  409: "changed",
  422: "invalid",
  429: "rateLimited",
};

export function protectErrorKey(error: unknown): string {
  if (!isApiClientError(error)) return "generic";
  return BY_CODE[error.code] ?? BY_STATUS[error.status] ?? "generic";
}
