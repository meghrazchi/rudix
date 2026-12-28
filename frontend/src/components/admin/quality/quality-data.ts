import type { ChartRow } from "@/components/ui/charts/types";
import type {
  TrustAnalyticsResponse,
  TrustTrendPoint,
} from "@/lib/api/trust_analytics";

/** Shares of the whole window; null when there was no answer. */
export function shares(data: TrustAnalyticsResponse | undefined) {
  if (!data || data.total_answers === 0) return null;
  const missed = data.trust_distribution.not_found_count;
  return {
    answered: 1 - missed / data.total_answers,
    highTrust: data.trust_distribution.high_count / data.total_answers,
    confidence: data.avg_confidence_score ?? null,
    citations: data.avg_citation_support_score ?? null,
  };
}

/** Daily values; a day without answers has no share, so it leaves a gap. */
export function trendRows(
  points: readonly TrustTrendPoint[],
  day: (date: string) => string,
): ChartRow[] {
  const answered = points.filter((point) => point.answer_count > 0);
  return answered.map((point) => ({
    category: day(point.date),
    values: {
      answered: 1 - point.not_found_count / point.answer_count,
      highTrust: point.high_trust_count / point.answer_count,
      confidence: point.avg_confidence_score ?? null,
      citations: point.avg_citation_support_score ?? null,
    },
  }));
}
