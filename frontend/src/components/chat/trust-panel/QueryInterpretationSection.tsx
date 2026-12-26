import { useTranslations } from "next-intl";

import { queryComplexityLabel } from "@/components/chat/trust-panel/trust-format";
import {
  SectionHeader,
  StatRow,
} from "@/components/chat/trust-panel/TrustPrimitives";
import type { QueryInterpretationRecord } from "@/lib/api/trust_metadata";

export function QueryInterpretationSection({
  queryInterpretation,
}: {
  queryInterpretation: QueryInterpretationRecord;
}) {
  const t = useTranslations("chat.trustPanel");
  return (
    <div className="space-y-2">
      <SectionHeader icon="manage_search" label={t("query.title")} />
      <div className="grid grid-cols-2 gap-x-6 gap-y-0.5">
        <StatRow
          label={t("query.intent")}
          value={queryInterpretation.intent_label}
        />
        <StatRow
          label={t("query.strategy")}
          value={queryInterpretation.retrieval_strategy}
        />
        <StatRow
          label={t("query.complexity")}
          value={queryComplexityLabel(queryInterpretation.complexity, t)}
        />
      </div>
      {queryInterpretation.rewrite_preview_enabled ? (
        <div className="space-y-2">
          {queryInterpretation.rewritten_query_preview ? (
            <div className="border-app-border bg-app-surface rounded-lg border px-3 py-2">
              <p className="text-app-ink-muted text-xs font-semibold">
                {t("query.rewritePreview")}
              </p>
              <p className="text-app-ink mt-1 text-xs leading-snug">
                {queryInterpretation.rewritten_query_preview}
              </p>
            </div>
          ) : null}
          {queryInterpretation.sub_queries.length > 0 ? (
            <div className="border-app-border bg-app-surface space-y-1 rounded-lg border px-3 py-2">
              <p className="text-app-ink-muted text-xs font-semibold">
                {t("query.subQueries")}
              </p>
              <div className="space-y-1">
                {queryInterpretation.sub_queries.map((subQuery, index) => (
                  <div
                    key={`${queryInterpretation.retrieval_strategy}-${index}-${subQuery}`}
                    className="bg-app-surface text-app-ink rounded-md px-2 py-1 text-xs leading-snug"
                  >
                    {subQuery}
                  </div>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : (
        <p className="text-app-ink-muted text-xs">
          {t("query.rewriteDisabled")}
        </p>
      )}
    </div>
  );
}
