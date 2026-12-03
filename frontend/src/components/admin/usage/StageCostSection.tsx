"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { HorizontalBarChart } from "@/components/admin/AdminBarChartsLazy";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import {
  getUsageStageCosts,
  type UsageStageCostsResponse,
} from "@/lib/api/admin-usage";
import { queryKeys } from "@/lib/api/query";
import { formatInteger, formatPercentage, formatUsd } from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";

/**
 * Ledger stages that only embed text; providers never cache their input.
 * Keep in sync with the backend token-ledger stage names (pipeline stages in
 * backend/app/application/chat/pipeline/stages/): add any new embedding-only
 * stage here, or the cached-input share will come out too low.
 */
const EMBEDDING_STAGES: ReadonlySet<string> = new Set(["retrieve"]);

/** Per-stage chat cost and cost per question (0.9.0, R09-09). */
export function StageCostSection({
  from,
  to,
  enabled = true,
}: {
  from: string;
  to: string;
  enabled?: boolean;
}) {
  const t = useTranslations("adminUsage.stageCosts");
  const query = useQuery<UsageStageCostsResponse>({
    queryKey: queryKeys.admin.stageCosts({ from, to }),
    queryFn: () => getUsageStageCosts({ from, to }),
    enabled,
  });

  const stageLabel = (stage: string): string =>
    t.has(`stages.${stage}`) ? t(`stages.${stage}`) : stage;
  const planLabel = (plan: string): string =>
    t.has(`plans.${plan}`) ? t(`plans.${plan}`) : plan;

  return (
    <section
      aria-labelledby="stage-costs-title"
      className="rounded-2xl border border-[#d7d4e8] bg-white p-5 shadow-sm"
    >
      <h2
        id="stage-costs-title"
        className="mb-1 text-lg font-bold text-[#2a2640]"
      >
        {t("title")}
      </h2>
      <p className="mb-4 text-sm text-[#68647b]">{t("description")}</p>
      <StageCostBody
        query={query}
        stageLabel={stageLabel}
        planLabel={planLabel}
      />
    </section>
  );
}

function StageCostBody({
  query,
  stageLabel,
  planLabel,
}: {
  query: ReturnType<typeof useQuery<UsageStageCostsResponse>>;
  stageLabel: (stage: string) => string;
  planLabel: (plan: string) => string;
}) {
  const t = useTranslations("adminUsage.stageCosts");
  if (query.isLoading) {
    return (
      <div aria-label={t("loading")}>
        <SkeletonBlock rows={4} />
      </div>
    );
  }
  if (query.isError) {
    if (isForbiddenError(query.error)) {
      return (
        <ForbiddenState
          title={t("forbiddenTitle")}
          description={t("forbiddenDescription")}
          requestId={extractRequestIdFromError(query.error)}
        />
      );
    }
    return (
      <ErrorState
        error={query.error}
        onRetry={() => void query.refetch()}
        compact
      />
    );
  }
  const data = query.data;
  if (!data || (data.question_count === 0 && data.cancelled_count === 0)) {
    return (
      <EmptyState title={t("emptyTitle")} description={t("emptyDescription")} />
    );
  }

  const chartData = data.stages
    .map((row) => ({ label: stageLabel(row.stage), value: row.cost_usd ?? 0 }))
    .filter((point) => point.value > 0);
  const tokenData = data.stages
    .map((row) => ({
      label: stageLabel(row.stage),
      value: (row.prompt_tokens ?? 0) + (row.completion_tokens ?? 0),
    }))
    .filter((point) => point.value > 0);
  const unrecordedCount = data.unrecorded_breakdown_count ?? 0;
  // R12-04: share of LLM prompt tokens served from the provider's prompt cache.
  // Embedding stages are never cached, so they stay out of the denominator.
  const llmStages = data.stages.filter(
    (row) => !EMBEDDING_STAGES.has(row.stage),
  );
  const promptTotal = llmStages.reduce(
    (sum, row) => sum + (row.prompt_tokens ?? 0),
    0,
  );
  const cachedTotal = llmStages.reduce(
    (sum, row) => sum + (row.cached_tokens ?? 0),
    0,
  );
  const cachedShare = promptTotal > 0 ? cachedTotal / promptTotal : null;

  return (
    <div className="space-y-5">
      <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <Metric label={t("totalCost")} value={formatUsd(data.total_cost_usd)} />
        <Metric
          label={t("costPerQuestion")}
          value={formatUsd(data.cost_per_question_usd)}
        />
        <Metric
          label={t("questions")}
          value={formatInteger(data.question_count)}
        />
        <Metric
          label={t("cancelled")}
          value={formatInteger(data.cancelled_count)}
        />
        <Metric
          label={t("cachedShare")}
          value={formatPercentage(cachedShare)}
        />
      </dl>

      {chartData.length > 0 ? (
        <HorizontalBarChart
          data={chartData}
          labelWidth={150}
          formatValue={formatUsd}
        />
      ) : (
        <p className="text-sm text-[#68647b]">{t("noCostReported")}</p>
      )}

      {tokenData.length > 0 ? (
        <div>
          <h3 className="mb-2 text-sm font-semibold text-[#2a2640]">
            {t("tokenChartTitle")}
          </h3>
          <HorizontalBarChart
            data={tokenData}
            labelWidth={150}
            formatValue={formatInteger}
          />
        </div>
      ) : null}

      <div className="overflow-x-auto">
        <table className="min-w-full text-sm">
          <caption className="sr-only">{t("stageTableCaption")}</caption>
          <thead className="border-b border-[#ece9f8] text-xs text-[#6b6895]">
            <tr>
              <th className="px-3 py-2 text-start">{t("stage")}</th>
              <th className="px-3 py-2 text-end">{t("promptTokens")}</th>
              <th className="px-3 py-2 text-end">{t("completionTokens")}</th>
              <th className="px-3 py-2 text-end">{t("cost")}</th>
              <th className="px-3 py-2 text-end">{t("runs")}</th>
              <th className="px-3 py-2 text-end">{t("cachedTokens")}</th>
              <th className="px-3 py-2 text-end">{t("cacheWriteTokens")}</th>
              <th className="px-3 py-2 text-end">{t("calls")}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#ece9f8]">
            {data.stages.map((row) => (
              <tr key={row.stage}>
                <td className="px-3 py-2 text-[#2a2640]">
                  {stageLabel(row.stage)}
                  {row.estimated ? (
                    <span className="ms-2 rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-800">
                      {t("estimated")}
                    </span>
                  ) : null}
                </td>
                <td className="px-3 py-2 text-end">
                  {formatInteger(row.prompt_tokens ?? 0)}
                </td>
                <td className="px-3 py-2 text-end">
                  {formatInteger(row.completion_tokens ?? 0)}
                </td>
                <td className="px-3 py-2 text-end">
                  {formatUsd(row.cost_usd)}
                </td>
                <td className="px-3 py-2 text-end">
                  {formatInteger(row.run_count ?? 0)}
                </td>
                <td className="px-3 py-2 text-end">
                  {formatInteger(row.cached_tokens ?? 0)}
                </td>
                <td className="px-3 py-2 text-end">
                  {formatInteger(row.cache_write_tokens ?? 0)}
                </td>
                <td className="px-3 py-2 text-end">
                  {formatInteger(row.call_count ?? 0)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="overflow-x-auto">
        <table className="min-w-full text-sm">
          <caption className="sr-only">{t("planTableCaption")}</caption>
          <thead className="border-b border-[#ece9f8] text-xs text-[#6b6895]">
            <tr>
              <th className="px-3 py-2 text-start">{t("plan")}</th>
              <th className="px-3 py-2 text-end">{t("questions")}</th>
              <th className="px-3 py-2 text-end">{t("cost")}</th>
              <th className="px-3 py-2 text-end">{t("costPerQuestion")}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#ece9f8]">
            {data.plans.map((row) => (
              <tr key={row.plan_key}>
                <td className="px-3 py-2 text-[#2a2640]">
                  {planLabel(row.plan_key)}
                </td>
                <td className="px-3 py-2 text-end">
                  {formatInteger(row.question_count ?? 0)}
                </td>
                <td className="px-3 py-2 text-end">
                  {formatUsd(row.cost_usd)}
                </td>
                <td className="px-3 py-2 text-end">
                  {formatUsd(row.cost_per_question_usd)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {unrecordedCount > 0 ? (
        <p className="text-xs text-[#68647b]">
          {t("unrecordedNote", { count: unrecordedCount })}
        </p>
      ) : null}
    </div>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-[#ece9f8] bg-[#faf9ff] px-4 py-3">
      <dt className="text-xs font-semibold text-[#6b6895]">{label}</dt>
      <dd className="mt-1 text-lg font-bold text-[#2a2640]">{value}</dd>
    </div>
  );
}
