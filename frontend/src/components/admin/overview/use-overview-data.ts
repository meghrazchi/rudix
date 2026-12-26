"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import {
  answerQuality,
  questionRows,
  questionTotals,
  qualityRows,
  topCostModel,
  usageRows,
  usageTotals,
  type BucketUnit,
} from "@/components/admin/overview/overview-data";
import {
  periodWindows,
  type DateWindow,
  type Period,
} from "@/components/admin/insights/period";
import { getUsageDashboard } from "@/lib/api/admin-usage";
import { getQueryAnalyticsTrends } from "@/lib/api/query-analytics";
import { queryKeys } from "@/lib/api/query";
import { getTrustAnalytics } from "@/lib/api/trust_analytics";

const STALE_MS = 5 * 60_000;

/**
 * Figures and charts of the admin overview, from four requests. Question and
 * trust trends are daily, so one request covers this period and the one
 * before; distinct people cannot be added up, so usage is asked per period.
 */
export function useOverviewData(period: Period) {
  const windows = useMemo(() => periodWindows(period), [period]);
  const { current, previous } = windows;
  // 90 days are drawn by week; the trust endpoint also stops at 90 days.
  const unit: BucketUnit = period === "90d" ? "week" : "day";
  const both = { from: previous.from, to: current.to };
  const trustWindow = period === "90d" ? current : both;
  const usageQuery = (window: DateWindow) => ({
    ...window,
    granularity: unit,
    feature_area: "all" as const,
  });

  const questions = useQuery({
    queryKey: queryKeys.queryAnalytics.trends(both),
    queryFn: () => getQueryAnalyticsTrends(both),
    staleTime: STALE_MS,
  });
  const usage = useQuery({
    queryKey: queryKeys.admin.dashboard(usageQuery(current)),
    queryFn: () => getUsageDashboard(usageQuery(current)),
    staleTime: STALE_MS,
  });
  const usageBefore = useQuery({
    queryKey: queryKeys.admin.dashboard(usageQuery(previous)),
    queryFn: () => getUsageDashboard(usageQuery(previous)),
    staleTime: STALE_MS,
  });
  const trust = useQuery({
    queryKey: queryKeys.admin.trustAnalytics(trustWindow),
    queryFn: () => getTrustAnalytics(trustWindow),
    staleTime: STALE_MS,
  });

  const questionPoints = questions.data?.points ?? [];
  const trustPoints = trust.data?.daily_trends ?? [];
  return {
    unit,
    questions: {
      query: questions,
      total: questionTotals(questionPoints, current, previous),
      rows: questionRows(questionPoints, current, unit),
    },
    usage: {
      query: usage,
      ...usageTotals(usage.data, usageBefore.data),
      rows: usageRows(usage.data, current, unit),
      topModel: topCostModel(usage.data),
      documentsReady: usage.data?.totals.documents
        ? usage.data.totals.indexed_documents
        : null,
    },
    quality: {
      query: trust,
      now: answerQuality(trustPoints, current),
      before: answerQuality(trustPoints, previous),
      rows: qualityRows(trustPoints, current, unit),
    },
  };
}

export type OverviewData = ReturnType<typeof useOverviewData>;
