"use client";

import { useCallback } from "react";
import { useLocale, useTranslations } from "next-intl";

import type { SupportedLocale } from "@/i18n/routing";
import { formatNumber, formatPercent } from "@/lib/i18n-format";

/** Server names of the same thing, and the name of the message for it. */
const NAMES = {
  overall_score: "overall",
  retrieval_hit_rate: "found",
  hit_rate_at_k: "found",
  retrieval_score: "found",
  mrr: "foundEarly",
  retrieval_mrr: "foundEarly",
  recall_at_k: "foundAll",
  context_recall: "foundAll",
  precision_at_k: "foundOnly",
  context_precision: "foundOnly",
  ndcg_at_k: "foundOrder",
  citation_accuracy_score: "citations",
  citation_precision: "citations",
  citation_recall: "citationsAll",
  faithfulness_score: "faithful",
  faithfulness: "faithful",
  answer_relevance_score: "relevant",
  relevance: "relevant",
  answer_relevance: "relevant",
  correctness: "correct",
  correctness_required_facts: "facts",
  correctness_expected_answer: "likeExpected",
  language_match: "language",
  language_adherence_score: "language",
  forbidden_content_violation: "forbidden",
  not_found_rate: "notFound",
  refusal_accuracy_score: "refusal",
  accuracy: "refusal",
  safety_pass_rate: "safety",
  latency_ms_average: "time",
  latency_ms_p95: "slowest",
  cost_usd_total: "cost",
  cost_usd_per_question: "costPerQuestion",
  invalid_json_rate: "unreadable",
  timeout_rate: "timeouts",
  fallback_frequency: "fallback",
} as const;

export type MetricName = keyof typeof NAMES;

const isKnown = (name: string): name is MetricName => name in NAMES;

/** A number of the server in words; an unknown one keeps a readable name. */
export function useMetricName(): (metric: string) => string {
  const t = useTranslations("evaluations.metrics");
  return useCallback(
    (metric) => {
      const name = metric
        .slice(metric.lastIndexOf(".") + 1)
        .replace(/_(min|max)$/, "");
      return isKnown(name) ? t(NAMES[name]) : name.replaceAll("_", " ");
    },
    [t],
  );
}

export function useMoneyText(): (value: unknown) => string {
  const locale = useLocale() as SupportedLocale;
  return useCallback(
    (value) =>
      typeof value === "number"
        ? formatNumber(value, locale, {
            style: "currency",
            currency: "USD",
            maximumFractionDigits: 4,
          })
        : "-",
    [locale],
  );
}

/** Seconds for people; the server counts milliseconds. */
export function useSecondsText(): (value: unknown) => string {
  const locale = useLocale() as SupportedLocale;
  return useCallback(
    (value) =>
      typeof value === "number"
        ? formatNumber(value / 1000, locale, {
            style: "unit",
            unit: "second",
            maximumFractionDigits: 1,
          })
        : "-",
    [locale],
  );
}

/** The value of a metric in its own unit, or a dash. */
export function useMetricValue(): (metric: string, value: unknown) => string {
  const locale = useLocale() as SupportedLocale;
  const money = useMoneyText();
  const seconds = useSecondsText();
  return useCallback(
    (metric, value) => {
      if (typeof value !== "number" || !Number.isFinite(value)) return "-";
      if (metric.includes("latency")) return seconds(value);
      if (metric.includes("cost")) return money(value);
      if (/tokens|calls|items|total|count/.test(metric)) {
        return formatNumber(value, locale, { maximumFractionDigits: 1 });
      }
      return formatPercent(value, locale, 0);
    },
    [locale, money, seconds],
  );
}
