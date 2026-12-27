"use client";

import { ArrowDownRight, ArrowRight, ArrowUpRight } from "lucide-react";
import clsx from "clsx";
import { useLocale, useTranslations } from "next-intl";

import { StateText } from "@/components/admin/kit/StateText";
import { wordFor } from "@/components/admin/kit/words";
import type { SupportedLocale } from "@/i18n/routing";
import { formatNumber, formatPercent } from "@/lib/i18n-format";

export const RUN_STATUSES = [
  "queued",
  "running",
  "completed",
  "failed",
  "cancelling",
  "cancelled",
] as const;

const OUTCOMES = ["completed_with_errors", "budget_exceeded"];

/** State of a check in words; how it ended when that says more. */
export function RunState({
  status,
  outcome,
}: {
  status: string;
  outcome?: string | null;
}) {
  const t = useTranslations("evaluations");
  if (outcome && OUTCOMES.includes(outcome)) {
    return <StateText tone="warning" label={t(`outcome.${outcome}`)} />;
  }
  return (
    <StateText
      tone={status === "failed" ? "danger" : "neutral"}
      label={wordFor(RUN_STATUSES, status, (known) => t(`status.${known}`))}
    />
  );
}

/** A score from 0 to 1 as a percentage, or a dash. */
export function useScoreText(): (value: unknown) => string {
  const locale = useLocale() as SupportedLocale;
  return (value) =>
    typeof value === "number" && Number.isFinite(value)
      ? formatPercent(value, locale, 0)
      : "-";
}

const DIRECTION = {
  better: { icon: ArrowUpRight, ink: "text-app-success" },
  worse: { icon: ArrowDownRight, ink: "text-app-danger" },
  same: { icon: ArrowRight, ink: "text-app-ink-subtle" },
} as const;

/** Points up or down between two real scores; a dash without two. */
export function Change({ value }: { value: number | null }) {
  const t = useTranslations("evaluations.change");
  const locale = useLocale() as SupportedLocale;
  if (value === null) return <span>-</span>;
  const points = Math.round(value * 100);
  const direction = points > 0 ? "better" : points < 0 ? "worse" : "same";
  const { icon: Icon, ink } = DIRECTION[direction];
  return (
    <span className={clsx("inline-flex items-center gap-1", ink)}>
      <Icon aria-hidden="true" className="h-4 w-4 shrink-0" />
      {t(direction, {
        count: Math.abs(points),
        points: formatNumber(Math.abs(points), locale),
      })}
    </span>
  );
}
