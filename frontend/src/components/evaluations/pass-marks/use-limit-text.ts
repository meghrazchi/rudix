"use client";

import { useTranslations } from "next-intl";

import {
  useMetricName,
  useMetricValue,
} from "@/components/evaluations/shared/metrics";

/** "Faithful to the sources: at least 80%". */
export function useLimitText(): (key: string, value: number) => string {
  const t = useTranslations("evaluations.passMarks");
  const metricName = useMetricName();
  const metricValue = useMetricValue();
  return (key, value) =>
    t(key.endsWith("_max") ? "atMost" : "atLeast", {
      name: metricName(key),
      value: metricValue(key, value),
    });
}
