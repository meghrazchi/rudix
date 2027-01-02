"use client";

import clsx from "clsx";
import { useTranslations } from "next-intl";

import {
  StatusText,
  type StatusTextTone,
} from "@/components/documents/StatusText";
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
  "workflow_read_documents",
  "workflow_draft_sections",
  "workflow_check_sources",
  "workflow_build_report",
]);

const OUTCOME_TONE: Record<OutcomeTone, StatusTextTone> = {
  success: "neutral",
  pending: "warning",
  neutral: "neutral",
  failed: "danger",
};

type Translate = ReturnType<typeof useTranslations>;

function rowTitle(row: ProgressRow, t: Translate): string {
  if (row.kind === "model") return t("rows.model");
  if (row.kind === "final") return t("rows.final");
  return KNOWN_TOOLS.has(row.name)
    ? t(`tools.${row.name}`)
    : t("tools.fallback", { tool: row.name });
}

/** Why the task does not go on: it waits, or it used up its limits. */
function StateNotice({
  run,
  t,
}: {
  run: AgentRunDetailResponse;
  t: Translate;
}) {
  const state = runProgressState(run);
  if (state !== "approval_pending" && state !== "budget_reached") return null;
  const isWaiting = state === "approval_pending";
  return (
    <div
      role="status"
      data-testid={
        isWaiting ? "agent-progress-approval" : "agent-progress-budget"
      }
    >
      <StatusText
        tone="warning"
        label={
          isWaiting
            ? t("state.approvalTitle")
            : t("state.budgetTitle", {
                kind: t(`budgetKinds.${budgetKindOf(run) as BudgetKind}`),
              })
        }
      />
      <p className="text-app-ink-muted text-sm">
        {t(
          isWaiting
            ? "state.approvalBody"
            : budgetStoppedWithoutAnswer(run)
              ? "state.budgetFailedBody"
              : "state.budgetBody",
        )}
      </p>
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
  /** Tighter rows, for the side panel of the chat. */
  compact?: boolean;
}) {
  const t = useTranslations("agentWorkspace.progress");
  const rows = progressRows(run);
  const budget = budgetView(run);
  const totals = run.usage?.totals;
  const usage: [string, string][] = [
    [
      t("usage.tokens"),
      budget.tokensLimit != null
        ? t("usage.tokensOf", {
            used: formatTokens(budget.tokensUsed),
            limit: formatTokens(budget.tokensLimit),
          })
        : formatTokens(budget.tokensUsed),
    ],
    [t("usage.cachedTokens"), formatTokens(totals?.cached_tokens ?? 0)],
    [
      t("usage.cost"),
      budget.costLimit != null
        ? t("usage.costOf", {
            used: formatUsd(budget.costUsed),
            limit: formatUsd(budget.costLimit),
          })
        : formatUsd(budget.costUsed),
    ],
    [t("usage.cacheHits"), String(totals?.cache_hits ?? 0)],
  ];

  return (
    <section
      aria-label={t("title")}
      data-testid="agent-run-progress"
      className={clsx("text-sm", compact ? "space-y-2" : "space-y-4")}
    >
      <StateNotice run={run} t={t} />
      <dl className="flex flex-wrap gap-x-8 gap-y-2">
        {usage.map(([label, value]) => (
          <div key={label}>
            <dt className="text-app-ink-subtle">{label}</dt>
            <dd className="text-app-ink">{value}</dd>
          </div>
        ))}
      </dl>
      {rows.length === 0 ? (
        <p className="text-app-ink-muted">{t("empty")}</p>
      ) : (
        <ol className="divide-app-border border-app-border divide-y border-y">
          {rows.map((row, index) => (
            <li
              key={row.key}
              className={clsx("flex gap-3", compact ? "py-1.5" : "py-2.5")}
            >
              <span className="text-app-ink-subtle w-5 shrink-0 text-end">
                {index + 1}
              </span>
              <div className="min-w-0">
                <p className="flex flex-wrap items-baseline gap-x-3">
                  <span className="text-app-ink">{rowTitle(row, t)}</span>
                  {row.outcome ? (
                    <StatusText
                      tone={OUTCOME_TONE[outcomeView(row.outcome).tone]}
                      label={t(`outcome.${outcomeView(row.outcome).labelKey}`, {
                        code: row.outcome,
                      })}
                    />
                  ) : null}
                  {row.cacheHit ? (
                    <span className="text-app-ink-subtle">{t("cacheHit")}</span>
                  ) : null}
                </p>
                {row.totalTokens > 0 || row.cachedTokens > 0 ? (
                  <p className="text-app-ink-subtle">
                    {t("rows.tokens", {
                      count: formatTokens(row.totalTokens),
                      cached: formatTokens(row.cachedTokens),
                    })}
                  </p>
                ) : null}
              </div>
            </li>
          ))}
        </ol>
      )}
      {run.usage?.truncated ? (
        <p className="text-app-ink-muted">{t("truncated")}</p>
      ) : null}
    </section>
  );
}
