"use client";

import { useTranslations } from "next-intl";

import { When } from "@/components/admin/kit/When";
import type { useRecentResults } from "@/components/evaluations/shared/use-recent-results";

/**
 * When a set was last checked. A set that is not in the list of recent checks
 * is "never" only when that list is complete.
 */
export function LastChecked({
  setId,
  recent: { query, results, complete },
}: {
  setId: string;
  recent: ReturnType<typeof useRecentResults>;
}) {
  const t = useTranslations("evaluations.lastChecked");
  const result = results.get(setId);
  if (result?.runningId) return <>{t("now")}</>;
  if (result?.last) {
    return <When value={result.last.completed_at ?? result.last.created_at} />;
  }
  if (query.isError) return <>{t("unknown")}</>;
  if (query.isPending) return <>...</>;
  return <>{complete ? t("never") : t("notRecent")}</>;
}
