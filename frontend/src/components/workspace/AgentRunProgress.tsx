"use client";

import { useTranslations } from "next-intl";

import {
  budgetKindOf,
  budgetStoppedWithoutAnswer,
  type BudgetKind,
  budgetView,
  formatTokens,
  formatUsd,
  outcomeView,
  type OutcomeTone,
  progressRows,
  runProgressState,
  type ProgressRow,
} from "@/components/workspace/agent-run-progress";
import type { AgentRunDetailResponse } from "@/lib/api/agent";

const KNOWN_TOOLS = new Set([
  "search_documents",
  "get_document_detail",
  "list_document_chunks",
  "answer_from_context",
  "summarize_document",
  "compare_documents",
  "list_documents",
  "get_document_outline",
  "read_chunks",
  "get_related_documents",
  "explain_relation",
]);

const TONE_CLASS: Record<OutcomeTone, string> = {
  success: "text-emerald-700",
  pending: "text-amber-700",
  neutral: "text-[#68647b]",
  failed: "text-rose-700",
};

type Translate = ReturnType<typeof useTranslations>;

function rowTitle(row: ProgressRow, t: Translate): string {
  if (row.kind === "model") return t("rows.model");
  if (row.kind === "final") return t("rows.final");
  return KNOWN_TOOLS.has(row.name)
    ? t(`tools.${row.name}`)
    : t("tools.fallback", { tool: row.name });
}

function StateBanner({
  run,
  t,
}: {
  run: AgentRunDetailResponse;
  t: Translate;
}) {
  const state = runProgressState(run);
  if (state === "approval_pending") {
    return (
      <div
        role="status"
        data-testid="agent-progress-approval"
        className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2"
      >
        <p className="text-sm font-semibold text-amber-950">
          {t("state.approvalTitle")}
        </p>
        <p className="text-[12px] text-amber-900">{t("state.approvalBody")}</p>
      </div>
    );
  }
  if (state === "budget_reached") {
    const kind = budgetKindOf(run) as BudgetKind;
    return (
      <div
        role="status"
        data-testid="agent-progress-budget"
        className="rounded-lg border border-orange-200 bg-orange-50 px-3 py-2"
      >
        <p className="text-sm font-semibold text-orange-950">
          {t("state.budgetTitle", { kind: t(`budgetKinds.${kind}`) })}
        </p>
        <p className="text-[12px] text-orange-900">
          {t(
            budgetStoppedWithoutAnswer(run)
              ? "state.budgetFailedBody"
              : "state.budgetBody",
          )}
        </p>
      </div>
    );
  }
  return null;
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-[#e4e1f2] bg-[#faf9ff] px-3 py-2">
      <p className="text-[10px] font-bold tracking-wide text-[#9993b0] uppercase">
        {label}
      </p>
      <p className="mt-0.5 text-sm font-bold text-[#2a2640]">{value}</p>
    </div>
  );
}

/**
 * Steps taken by an agent run (tool, purpose, outcome), tokens and cost, cache
 * hits, and the state of a run that a budget ended or that waits for approval.
 * Shows counts and tool names only; never arguments or results.
 */
export function AgentRunProgress({
  run,
  compact = false,
}: {
  run: AgentRunDetailResponse;
  compact?: boolean;
}) {
  const t = useTranslations("agentWorkspace.progress");
  const rows = progressRows(run);
  const budget = budgetView(run);
  const totals = run.usage?.totals;
  const tokens =
    budget.tokensLimit != null
      ? t("usage.tokensOf", {
          used: formatTokens(budget.tokensUsed),
          limit: formatTokens(budget.tokensLimit),
        })
      : formatTokens(budget.tokensUsed);
  const cost =
    budget.costLimit != null
      ? t("usage.costOf", {
          used: formatUsd(budget.costUsed),
          limit: formatUsd(budget.costLimit),
        })
      : formatUsd(budget.costUsed);

  return (
    <section
      aria-label={t("title")}
      data-testid="agent-run-progress"
      className="space-y-3"
    >
      <StateBanner run={run} t={t} />
      <div
        className={`grid gap-2 ${compact ? "grid-cols-2" : "sm:grid-cols-2 xl:grid-cols-4"}`}
      >
        <Metric label={t("usage.tokens")} value={tokens} />
        <Metric
          label={t("usage.cachedTokens")}
          value={formatTokens(totals?.cached_tokens ?? 0)}
        />
        <Metric label={t("usage.cost")} value={cost} />
        <Metric
          label={t("usage.cacheHits")}
          value={String(totals?.cache_hits ?? 0)}
        />
      </div>
      {rows.length === 0 ? (
        <p className="text-[12px] text-[#68647b]">{t("empty")}</p>
      ) : (
        <ol className="space-y-1.5">
          {rows.map((row, index) => (
            <li
              key={row.key}
              className="rounded-lg border border-[#e4e1f2] bg-white px-3 py-2"
            >
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[11px] font-bold text-[#9993b0]">
                  {index + 1}
                </span>
                <span className="text-sm font-semibold text-[#2a2640]">
                  {rowTitle(row, t)}
                </span>
                {row.kind === "tool" && row.name && (
                  <span className="rounded bg-[#ece8ff] px-1.5 py-0.5 font-mono text-[10px] text-[#3525cd]">
                    {row.name}
                  </span>
                )}
                {row.outcome && (
                  <span
                    className={`text-[11px] font-semibold ${TONE_CLASS[outcomeView(row.outcome).tone]}`}
                  >
                    {t(`outcome.${outcomeView(row.outcome).labelKey}`, {
                      code: row.outcome,
                    })}
                  </span>
                )}
                {row.cacheHit && (
                  <span className="rounded-full border border-sky-200 bg-sky-50 px-2 py-0.5 text-[10px] font-semibold text-sky-800">
                    {t("cacheHit")}
                  </span>
                )}
              </div>
              {(row.totalTokens > 0 || row.cachedTokens > 0) && (
                <p className="mt-0.5 text-[11px] text-[#68647b]">
                  {t("rows.tokens", {
                    count: formatTokens(row.totalTokens),
                    cached: formatTokens(row.cachedTokens),
                  })}
                </p>
              )}
            </li>
          ))}
        </ol>
      )}
      {run.usage?.truncated && (
        <p className="text-[11px] text-[#68647b]">{t("truncated")}</p>
      )}
    </section>
  );
}
