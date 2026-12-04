import type {
  AgentRunDetailResponse,
  AgentRunUsageEntry,
} from "@/lib/api/agent";

/** Budget kinds a tool-loop run reports in `outcome.budget_reached`. */
export type BudgetKind =
  | "steps"
  | "tool_calls"
  | "runtime"
  | "tokens"
  | "cost"
  | "repeated_calls"
  | "other";

const KNOWN_BUDGET_KINDS = new Set<string>([
  "steps",
  "tool_calls",
  "runtime",
  "tokens",
  "cost",
  "repeated_calls",
]);

export type RunProgressState =
  | "approval_pending"
  | "budget_reached"
  | "failed"
  | "cancelled"
  | "running"
  | "completed";

export type ProgressRow = {
  key: string;
  kind: "model" | "tool" | "final";
  /** Tool name for tool rows, empty otherwise. */
  name: string;
  /** `success` or a safe error code. */
  outcome: string | null;
  stopReason: string | null;
  totalTokens: number;
  cachedTokens: number;
  costUsd: number;
  cacheHit: boolean;
  durationMs: number;
};

export type RunBudgetView = {
  tokensUsed: number;
  tokensLimit: number | null;
  costUsed: number;
  costLimit: number | null;
};

function num(value: unknown): number | null {
  if (value == null || value === "") return null;
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? n : null;
}

function toBudgetKind(raw: unknown): BudgetKind | null {
  if (typeof raw !== "string" || !raw) return null;
  return KNOWN_BUDGET_KINDS.has(raw) ? (raw as BudgetKind) : "other";
}

/**
 * The budget that ended the run: the kind a run that answered reports in
 * `outcome.budget_reached`, or the one a run that failed with
 * `budget_exceeded` names in `error_details.details.budget`.
 */
export function budgetKindOf(run: AgentRunDetailResponse): BudgetKind | null {
  const reached = toBudgetKind(
    (run.outcome as Record<string, unknown> | undefined)?.budget_reached,
  );
  if (reached) return reached;
  const failure = run.error_details as Record<string, unknown> | undefined;
  if (failure?.code !== "budget_exceeded") return null;
  const details = failure.details as Record<string, unknown> | undefined;
  return toBudgetKind(details?.budget) ?? "other";
}

/** True when a budget ended the run before any grounded answer existed. */
export function budgetStoppedWithoutAnswer(
  run: AgentRunDetailResponse,
): boolean {
  return run.status === "failed" && budgetKindOf(run) !== null;
}

export function runProgressState(
  run: AgentRunDetailResponse,
): RunProgressState {
  if (
    run.status === "waiting_approval" ||
    (run.approvals ?? []).some((a) => a.status === "pending")
  ) {
    return "approval_pending";
  }
  if (budgetKindOf(run)) return "budget_reached";
  if (run.status === "failed") return "failed";
  if (run.status === "cancelled") return "cancelled";
  if (run.status === "completed") return "completed";
  return "running";
}

function rowOf(entry: AgentRunUsageEntry, index: number): ProgressRow {
  return {
    key: `${entry.kind}-${entry.sequence}-${index}`,
    kind:
      entry.kind === "model" || entry.kind === "final" ? entry.kind : "tool",
    name: entry.kind === "model" || entry.kind === "final" ? "" : entry.name,
    outcome: entry.outcome ?? null,
    stopReason: entry.stop_reason ?? null,
    totalTokens: entry.total_tokens ?? 0,
    cachedTokens: entry.cached_tokens ?? 0,
    costUsd: num(entry.cost_usd) ?? 0,
    cacheHit: entry.cache_hit === true,
    durationMs: entry.duration_ms ?? 0,
  };
}

export type OutcomeTone = "success" | "pending" | "neutral" | "failed";

/** Outcome codes that are not failures, with the label key and tone. */
export function outcomeView(outcome: string): {
  tone: OutcomeTone;
  labelKey: "success" | "approval" | "running" | "cancelled" | "failed";
} {
  switch (outcome) {
    case "success":
      return { tone: "success", labelKey: "success" };
    case "approval_required":
      return { tone: "pending", labelKey: "approval" };
    case "queued":
    case "running":
      return { tone: "neutral", labelKey: "running" };
    case "cancelled":
      return { tone: "neutral", labelKey: "cancelled" };
    default:
      return { tone: "failed", labelKey: "failed" };
  }
}

/**
 * Rows of the steps taken: the usage ledger of a tool-loop run, or the tool
 * calls of a plan run (which keep no ledger).
 */
export function progressRows(run: AgentRunDetailResponse): ProgressRow[] {
  const entries = run.usage?.entries ?? [];
  if (entries.length > 0) return entries.map(rowOf);
  return (run.tool_calls ?? []).map((call, index) => ({
    key: `call-${call.tool_call_id}-${index}`,
    kind: "tool" as const,
    name: call.tool_name,
    outcome: call.status === "succeeded" ? "success" : call.status,
    stopReason: null,
    totalTokens: 0,
    cachedTokens: 0,
    costUsd: 0,
    cacheHit: false,
    durationMs: call.latency_ms ?? 0,
  }));
}

export function budgetView(run: AgentRunDetailResponse): RunBudgetView {
  const costs = (run.costs ?? {}) as Record<string, unknown>;
  const budget = (run.budget ?? {}) as Record<string, unknown>;
  return {
    tokensUsed: run.usage?.totals?.total_tokens ?? num(costs.total_tokens) ?? 0,
    tokensLimit: num(budget.max_total_tokens),
    costUsed: num(run.total_cost_usd) ?? num(costs.total_cost_usd) ?? 0,
    costLimit: num(budget.max_total_cost_usd),
  };
}

export function formatTokens(value: number): string {
  return new Intl.NumberFormat("en-US").format(value);
}

export function formatUsd(value: number): string {
  return value > 0 && value < 0.01 ? "<$0.01" : `$${value.toFixed(2)}`;
}
