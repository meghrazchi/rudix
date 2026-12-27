"use client";

import { useQuery } from "@tanstack/react-query";

import {
  periodWindows,
  type DateWindow,
  type Period,
} from "@/components/admin/insights/period";
import type { BucketUnit } from "@/components/admin/overview/overview-data";
import { useUrlFilter, useUrlState } from "@/components/ui/use-url-state";
import {
  getUsageDashboard,
  type FeatureArea,
  type UsageDashboardQuery,
} from "@/lib/api/admin-usage";
import { queryKeys } from "@/lib/api/query";

export type UsageFilters = {
  area: FeatureArea;
  person: string | null;
  model: string | null;
};

export const NO_FILTERS: UsageFilters = {
  area: "all",
  person: null,
  model: null,
};

export const AREAS: readonly FeatureArea[] = [
  "all",
  "chat",
  "agent",
  "evaluation",
  "automation",
  "pipeline",
  "api",
];

/** Filters of the usage pages, kept in the address. */
export function useUsageFilters(): [
  UsageFilters,
  (next: UsageFilters) => void,
] {
  const [area, setArea] = useUrlState("area", NO_FILTERS.area, AREAS);
  const [person, setPerson] = useUrlFilter<string>("person");
  const [model, setModel] = useUrlFilter<string>("model");
  return [
    { area, person, model },
    (next) => {
      setArea(next.area);
      setPerson(next.person);
      setModel(next.model);
    },
  ];
}

/** Query of a window; empty filters stay out, so the overview shares its cache. */
export function usageQuery(
  window: DateWindow,
  unit: BucketUnit,
  { area, person, model }: UsageFilters,
): UsageDashboardQuery {
  return {
    ...window,
    granularity: unit,
    feature_area: area,
    ...(person ? { user_id: person } : {}),
    ...(model ? { model } : {}),
  };
}

/** Usage of the period and of the one before, with the filters applied. */
export function useUsageData(
  period: Period,
  filters: UsageFilters,
  enabled: boolean,
) {
  const { current, previous } = periodWindows(period);
  const unit: BucketUnit = period === "90d" ? "week" : "day";
  const now = usageQuery(current, unit, filters);
  const before = usageQuery(previous, unit, filters);
  const usage = useQuery({
    queryKey: queryKeys.admin.dashboard(now),
    queryFn: () => getUsageDashboard(now),
    enabled,
  });
  const usageBefore = useQuery({
    queryKey: queryKeys.admin.dashboard(before),
    queryFn: () => getUsageDashboard(before),
    enabled,
  });
  return { window: current, unit, query: now, usage, before: usageBefore.data };
}

export type UsageData = ReturnType<typeof useUsageData>;
