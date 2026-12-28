import type { AuditLogListItemResponse } from "@/lib/api/admin-usage";

/** Limits of a deployment for a weak or a slow answer. */
export type SignalLimits = { confidence: number; latencyMs: number };

export type RiskKind = "document" | "evaluation" | "weak" | "slow";

export type Problem = {
  id: string;
  kind: RiskKind;
  /** File name; the other kinds are named by their kind. */
  name: string | null;
  detail: string | null;
  at: string;
  href: string;
};

type Metadata = Record<string, unknown>;

function firstNumber(metadata: Metadata, keys: string[]): number | null {
  for (const key of keys) {
    const value = Number.parseFloat(String(metadata[key]));
    if (Number.isFinite(value)) return value;
  }
  return null;
}

/** Problems that the activity log tells about; one entry can hold two. */
export function auditProblems(
  event: AuditLogListItemResponse,
  limits: SignalLimits,
): Problem[] {
  const action = event.action.toLowerCase();
  const metadata = event.metadata as Metadata;
  const problem = (kind: RiskKind, href: string): Problem => ({
    id: `${kind}-${event.audit_log_id}`,
    kind,
    name: null,
    detail: event.resource_id ?? event.action,
    at: event.created_at,
    href,
  });
  if (action.includes("evaluation")) {
    const status = firstNumber(metadata, [
      "status_code",
      "statusCode",
      "http_status",
    ]);
    return action.includes("failed") || (status ?? 0) >= 500
      ? [problem("evaluation", "/evaluations")]
      : [];
  }
  if (!action.includes("chat") && !action.includes("query")) return [];
  const confidence = firstNumber(metadata, [
    "confidence",
    "answer_confidence",
    "avg_confidence",
    "confidence_score",
  ]);
  const latency = firstNumber(metadata, [
    "latency_ms",
    "avg_latency_ms",
    "duration_ms",
    "answer_latency_ms",
  ]);
  const log = "/admin/security/audit-log";
  const found: Problem[] = [];
  if (
    action.includes("low_confidence") ||
    (confidence !== null && confidence < limits.confidence)
  ) {
    found.push(problem("weak", log));
  }
  if (action.includes("high_latency") || (latency ?? 0) >= limits.latencyMs) {
    found.push(problem("slow", log));
  }
  return found;
}
