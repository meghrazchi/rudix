"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";
import { useQuery } from "@tanstack/react-query";

import { SectionState } from "@/components/ui/SectionState";
import { listKnowledgeGaps } from "@/lib/api/query-analytics";
import { queryKeys } from "@/lib/api/query";

export const GAPS_HREF = "/admin/insights/quality?tab=gaps";
const OPEN_GAPS = { status: "open" as const, limit: 5 };

/** Topics people asked about without a good answer, newest first. */
export function OpenQuestions() {
  const t = useTranslations("adminOverview.gaps");
  const gaps = useQuery({
    queryKey: queryKeys.queryAnalytics.gaps(OPEN_GAPS),
    queryFn: () => listKnowledgeGaps(OPEN_GAPS),
    staleTime: 60_000,
  });
  return (
    <section aria-labelledby="overview-gaps">
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="overview-gaps" className="text-app-ink text-base font-semibold">
          {t("title")}
        </h2>
        <Link
          href={GAPS_HREF}
          className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
        >
          {gaps.data?.total
            ? t("showAll", { count: gaps.data.total })
            : t("open")}
        </Link>
      </div>
      <SectionState
        isLoading={gaps.isPending}
        error={gaps.error}
        onRetry={() => void gaps.refetch()}
      >
        {gaps.data?.items.length ? (
          <ul className="border-app-border divide-app-border divide-y border-y">
            {gaps.data.items.map((gap) => (
              <li
                key={gap.gap_id}
                className="flex items-baseline justify-between gap-4 py-2.5 text-sm"
              >
                <span dir="auto" className="text-app-ink min-w-0 break-words">
                  {gap.topic_label}
                </span>
                <span className="text-app-ink-muted shrink-0">
                  {t("times", { count: gap.occurrence_count })}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-app-ink-muted text-sm">{t("empty")}</p>
        )}
      </SectionState>
    </section>
  );
}
