"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  FigureTable,
  type FigureColumn,
} from "@/components/admin/insights/FigureTable";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { ChartFrame } from "@/components/ui/ChartFrame";
import { SectionState } from "@/components/ui/SectionState";
import { StatTile } from "@/components/ui/StatTile";
import { DataTable } from "@/components/ui/table/DataTable";
import type { TableColumn } from "@/components/ui/table/types";
import {
  getUsageStageCosts,
  type PlanCostRow,
  type StageCostRow,
  type UsageStageCostsResponse,
} from "@/lib/api/admin-usage";
import { queryKeys } from "@/lib/api/query";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";

/**
 * Ledger stages that only embed text; providers never cache their input.
 * Keep in sync with the backend token-ledger stage names (pipeline stages in
 * backend/app/application/chat/pipeline/stages/): add any new embedding-only
 * stage here, or the cached-input share will come out too low.
 */
const EMBEDDING_STAGES: ReadonlySet<string> = new Set(["retrieve"]);

/** Per-stage chat cost and cost per question (0.9.0, R09-09). */
export function StageCostSection({ from, to }: { from: string; to: string }) {
  const t = useTranslations("adminUsage.stageCosts");
  const query = useQuery<UsageStageCostsResponse>({
    queryKey: queryKeys.admin.stageCosts({ from, to }),
    queryFn: () => getUsageStageCosts({ from, to }),
  });
  if (isForbiddenError(query.error)) {
    return (
      <ForbiddenState
        compact
        title={t("forbiddenTitle")}
        description={t("forbiddenDescription")}
        requestId={extractRequestIdFromError(query.error)}
      />
    );
  }
  const { data } = query;
  return (
    <SectionState
      isLoading={query.isPending}
      error={query.error}
      onRetry={() => void query.refetch()}
      isEmpty={data?.question_count === 0 && data.cancelled_count === 0}
      emptyTitle={t("emptyTitle")}
      emptyDescription={t("emptyDescription")}
    >
      {data ? <StageCosts data={data} /> : null}
    </SectionState>
  );
}

/** Row with the highest value and its share of the sum; null without any. */
function largest(rows: readonly { name: string; value: number }[]) {
  const sum = rows.reduce((total, row) => total + row.value, 0);
  if (sum <= 0) return null;
  // A sum above zero means that there is a first row.
  const top = [...rows].sort((a, b) => b.value - a.value)[0]!;
  return { name: top.name, share: top.value / sum };
}

function StageCosts({ data }: { data: UsageStageCostsResponse }) {
  const t = useTranslations("adminUsage.stageCosts");
  const figures = useFigures();
  const stageLabel = (stage: string): string =>
    t.has(`stages.${stage}`) ? t(`stages.${stage}`) : stage;
  const planLabel = (plan: string): string =>
    t.has(`plans.${plan}`) ? t(`plans.${plan}`) : plan;
  const money = (value: number | null | undefined) =>
    value == null ? null : figures.fineMoney(value);

  const stages = data.stages ?? [];
  // R12-04: share of LLM prompt tokens served from the provider's prompt cache.
  // Embedding stages are never cached, so they stay out of the denominator.
  const llmStages = stages.filter((row) => !EMBEDDING_STAGES.has(row.stage));
  const promptTotal = llmStages.reduce(
    (sum, row) => sum + row.prompt_tokens,
    0,
  );
  const cachedTotal = llmStages.reduce(
    (sum, row) => sum + row.cached_tokens,
    0,
  );

  const chart = (
    title: string,
    format: (value: number) => string,
    pick: (row: StageCostRow) => number,
    emptyHint?: string,
  ) => {
    const rows = stages
      .map((row) => ({ name: stageLabel(row.stage), value: pick(row) }))
      .filter((row) => row.value > 0)
      .sort((left, right) => right.value - left.value);
    const top = largest(rows);
    return (
      <ChartFrame
        kind="bar"
        title={title}
        summary={
          top
            ? t("largest", {
                name: top.name,
                share: figures.percent(top.share),
              })
            : ""
        }
        categoryLabel={t("stage")}
        series={[{ key: "value", label: title }]}
        rows={rows.map(({ name, value }) => ({
          category: name,
          values: { value },
        }))}
        formatValue={format}
        emptyHint={emptyHint}
      />
    );
  };

  const count = (
    id: string,
    header: string,
    pick: (row: StageCostRow) => number,
    defaultHidden = false,
  ): TableColumn<StageCostRow> => ({
    id,
    header,
    align: "end",
    defaultHidden,
    cell: (row) => figures.number(pick(row)),
    sortValue: pick,
  });
  const stageColumns: TableColumn<StageCostRow>[] = [
    {
      id: "stage",
      header: t("stage"),
      cell: (row) => stageLabel(row.stage),
      sortValue: (row) => stageLabel(row.stage),
    },
    {
      id: "cost",
      header: t("cost"),
      align: "end",
      cell: (row) =>
        row.estimated && row.cost_usd != null
          ? t("estimatedCost", { cost: figures.fineMoney(row.cost_usd) })
          : (money(row.cost_usd) ?? "-"),
      sortValue: (row) => row.cost_usd ?? null,
    },
    count("prompt", t("promptTokens"), (row) => row.prompt_tokens),
    count("completion", t("completionTokens"), (row) => row.completion_tokens),
    count("cached", t("cachedTokens"), (row) => row.cached_tokens),
    count("calls", t("calls"), (row) => row.call_count),
    count("runs", t("runs"), (row) => row.run_count, true),
    count(
      "writes",
      t("cacheWriteTokens"),
      (row) => row.cache_write_tokens,
      true,
    ),
  ];
  const planColumns: FigureColumn<PlanCostRow>[] = [
    {
      id: "plan",
      header: t("plan"),
      cell: (row) => planLabel(row.plan_key),
    },
    {
      id: "questions",
      header: t("questions"),
      align: "end",
      cell: (row) => figures.number(row.question_count),
    },
    {
      id: "cost",
      header: t("cost"),
      align: "end",
      wideOnly: true,
      cell: (row) => money(row.cost_usd) ?? "-",
    },
    {
      id: "each",
      header: t("costPerQuestion"),
      align: "end",
      cell: (row) => money(row.cost_per_question_usd) ?? "-",
    },
  ];

  return (
    <div className="space-y-6">
      <div className="grid gap-4 min-[420px]:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
        <StatTile
          label={t("costPerQuestion")}
          value={money(data.cost_per_question_usd)}
        />
        <StatTile label={t("totalCost")} value={money(data.total_cost_usd)} />
        <StatTile
          label={t("questions")}
          value={figures.number(data.question_count)}
        />
        <StatTile
          label={t("cancelled")}
          value={figures.number(data.cancelled_count)}
        />
        <StatTile
          label={t("cachedShare")}
          value={
            promptTotal > 0 ? figures.percent(cachedTotal / promptTotal) : null
          }
        />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        {chart(
          t("title"),
          figures.fineMoney,
          (row) => row.cost_usd ?? 0,
          t("noCostReported"),
        )}
        {chart(
          t("tokenChartTitle"),
          figures.compact,
          (row) => row.prompt_tokens + row.completion_tokens,
        )}
      </div>
      <Section title={t("stageTableCaption")} description={t("description")}>
        <DataTable
          label={t("stageTableCaption")}
          storageKey="usage-steps"
          columns={stageColumns}
          rows={stages}
          rowId={(row) => row.stage}
        />
      </Section>
      <Section title={t("planTableCaption")}>
        <FigureTable
          label={t("planTableCaption")}
          columns={planColumns}
          rows={data.plans ?? []}
          rowId={(row) => row.plan_key}
        />
      </Section>
      {data.unrecorded_breakdown_count > 0 ? (
        <p className="text-app-ink-muted text-sm">
          {t("unrecordedNote", { count: data.unrecorded_breakdown_count })}
        </p>
      ) : null}
    </div>
  );
}
