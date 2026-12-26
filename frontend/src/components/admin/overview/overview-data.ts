import type { UsageDashboardResponse } from "@/lib/api/admin-usage";
import type { QueryTrendPoint } from "@/lib/api/query-analytics";
import type { TrustTrendPoint } from "@/lib/api/trust_analytics";
import type { ChartRow } from "@/components/ui/charts/types";
import {
  bucketStarts,
  weekStart,
  type DateWindow,
} from "@/components/admin/insights/period";

export type BucketUnit = "day" | "week";

/** A figure of the period and of the one before; null when nothing exists. */
export type Compared = { value: number | null; previous: number | null };

export type AnswerQuality = {
  answers: number;
  /** Share of answers found in the documents. */
  answered: number | null;
  /** Share of answers with high trust. */
  highTrust: number | null;
};

const inWindow = (date: string, { from, to }: DateWindow) =>
  date >= from && date <= to;

const bucketOf = (date: string, unit: BucketUnit) =>
  unit === "day" ? date : weekStart(date);

/** Nothing in either period means there is no figure yet, not zero. */
function compared(value: number, previous: number): Compared {
  return value === 0 && previous === 0
    ? { value: null, previous: null }
    : { value, previous };
}

export function questionTotals(
  points: readonly QueryTrendPoint[],
  current: DateWindow,
  previous: DateWindow,
): Compared {
  const sum = (window: DateWindow) =>
    points
      .filter((point) => inWindow(point.date, window))
      .reduce((total, point) => total + point.total_queries, 0);
  return compared(sum(current), sum(previous));
}

/** Questions per day or week; empty when the period has none. */
export function questionRows(
  points: readonly QueryTrendPoint[],
  window: DateWindow,
  unit: BucketUnit,
): ChartRow[] {
  const byBucket = new Map<string, number>();
  for (const point of points) {
    if (!inWindow(point.date, window) || point.total_queries === 0) continue;
    const bucket = bucketOf(point.date, unit);
    byBucket.set(bucket, (byBucket.get(bucket) ?? 0) + point.total_queries);
  }
  if (byBucket.size === 0) return [];
  return bucketStarts(window, unit).map((category) => ({
    category,
    values: { questions: byBucket.get(category) ?? 0 },
  }));
}

/**
 * People, cost and tokens per bucket. The backend leaves out buckets without
 * any activity, which is a real zero once the organization has activity.
 */
export function usageRows(
  usage: UsageDashboardResponse | undefined,
  window: DateWindow,
  unit: BucketUnit,
): ChartRow[] {
  if (!usage || usage.series.length === 0) return [];
  const byStart = new Map(
    usage.series.map((point) => [point.period_start, point]),
  );
  return bucketStarts(window, unit).map((category) => {
    const point = byStart.get(category);
    return {
      category,
      values: {
        people: point?.active_users ?? 0,
        cost: point?.estimated_cost_usd ?? 0,
        input: point?.input_tokens ?? 0,
        output: point?.output_tokens ?? 0,
      },
    };
  });
}

export function usageTotals(
  current: UsageDashboardResponse | undefined,
  previous: UsageDashboardResponse | undefined,
): { people: Compared; cost: Compared } {
  const has = (usage?: UsageDashboardResponse) =>
    Boolean(usage && usage.series.length > 0);
  if (!current || (!has(current) && !has(previous))) {
    const none = { value: null, previous: null };
    return { people: none, cost: none };
  }
  return {
    people: {
      value: current.totals.active_users,
      previous: previous?.totals.active_users ?? null,
    },
    cost: {
      value: current.totals.estimated_cost_usd,
      previous: previous?.totals.estimated_cost_usd ?? null,
    },
  };
}

/** The model with the highest cost and its share of the model cost. */
export function topCostModel(
  usage: UsageDashboardResponse | undefined,
): { name: string; share: number } | null {
  const models = usage?.top_models ?? [];
  const total = models.reduce((sum, row) => sum + row.estimated_cost_usd, 0);
  if (total <= 0) return null;
  const top = models.reduce((best, row) =>
    row.estimated_cost_usd > best.estimated_cost_usd ? row : best,
  );
  return { name: top.model_name, share: top.estimated_cost_usd / total };
}

export function answerQuality(
  points: readonly TrustTrendPoint[],
  window: DateWindow,
): AnswerQuality {
  let answers = 0;
  let notFound = 0;
  let high = 0;
  for (const point of points) {
    if (!inWindow(point.date, window)) continue;
    answers += point.answer_count;
    notFound += point.not_found_count;
    high += point.high_trust_count;
  }
  return {
    answers,
    answered: answers === 0 ? null : (answers - notFound) / answers,
    highTrust: answers === 0 ? null : high / answers,
  };
}

/** Days or full weeks with answers only: a share of nothing does not exist. */
export function qualityRows(
  points: readonly TrustTrendPoint[],
  window: DateWindow,
  unit: BucketUnit,
): ChartRow[] {
  const starts = new Set(bucketStarts(window, unit));
  const byBucket = new Map<string, TrustTrendPoint[]>();
  for (const point of points) {
    if (!inWindow(point.date, window) || point.answer_count === 0) continue;
    const bucket = bucketOf(point.date, unit);
    if (!starts.has(bucket)) continue;
    byBucket.set(bucket, [...(byBucket.get(bucket) ?? []), point]);
  }
  return [...byBucket]
    .sort(([left], [right]) => left.localeCompare(right))
    .map(([category, bucket]) => {
      const { answered, highTrust } = answerQuality(bucket, window);
      return { category, values: { answered, highTrust } };
    });
}

/** Row with the highest value of a series. */
export function peakRow(rows: readonly ChartRow[], key: string): ChartRow {
  return rows.reduce((best, row) =>
    (row.values[key] as number) > (best.values[key] as number) ? row : best,
  );
}
