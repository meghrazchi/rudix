"use client";

import { useQuery } from "@tanstack/react-query";

import {
  periodWindows,
  type DateWindow,
} from "@/components/admin/insights/period";
import { usePeriod } from "@/components/admin/insights/PeriodSelect";

/**
 * Data of one report for the chosen period. Every report asks only for what it
 * shows; the same data in two reports is loaded once.
 */
export function useReport<T>(
  key: string,
  load: (window: DateWindow, days: number) => Promise<T>,
) {
  const [period] = usePeriod();
  const { current, days } = periodWindows(period);
  const query = useQuery({
    queryKey: ["reports", key, current],
    queryFn: () => load(current, days),
  });
  return {
    data: query.data,
    loading: query.isPending,
    error: query.error,
    onRetry: () => void query.refetch(),
  };
}
