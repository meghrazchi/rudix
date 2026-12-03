import { useFormatter, useTranslations } from "next-intl";

import {
  SectionHeader,
  StatRow,
} from "@/components/chat/trust-panel/TrustPrimitives";
import type { ResultCacheRecord } from "@/lib/api/trust_metadata";

/**
 * Result caches (R12-08): whether the answer was reused from an earlier answer under the
 * same access and sources, and when that answer was generated. Hidden when no cache served
 * this answer.
 */
export function ResultCacheSection({
  resultCache,
}: {
  resultCache: ResultCacheRecord | null;
}) {
  const t = useTranslations("chat.trustPanel.cache");
  const format = useFormatter();
  if (resultCache == null) {
    return null;
  }
  const generatedAt = resultCache.original_generated_at
    ? format.dateTime(new Date(resultCache.original_generated_at), {
        dateStyle: "medium",
        timeStyle: "short",
      })
    : null;

  return (
    <div className="space-y-2" data-testid="trust-result-cache">
      <SectionHeader icon="history" label={t("title")} />
      <div className="grid grid-cols-2 gap-x-6 gap-y-0.5">
        <StatRow
          label={t("answer")}
          value={
            resultCache.answer_served_from_cache
              ? t(
                  resultCache.answer_cache_kind === "semantic"
                    ? "servedSemantic"
                    : "servedExact",
                )
              : t("generated")
          }
        />
        <StatRow label={t("originalTime")} value={generatedAt} />
        {resultCache.retrieval_cache_hit ? (
          <StatRow label={t("search")} value={t("reused")} />
        ) : null}
        {resultCache.rewrite_cache_hit ? (
          <StatRow label={t("refinement")} value={t("reused")} />
        ) : null}
      </div>
    </div>
  );
}
