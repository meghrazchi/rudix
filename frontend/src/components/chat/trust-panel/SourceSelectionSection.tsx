import { useTranslations } from "next-intl";

import type { ChatDebugResponse } from "@/lib/api/chat";
import type { AnswerTrustMetadataResponse } from "@/lib/api/trust_metadata";

export type RetrievalDiagnostics =
  | AnswerTrustMetadataResponse["retrieval"]
  | ChatDebugResponse
  | null;

export function SourceSelectionSection({
  retrievalSummary,
  retrievalDiagnostics,
}: {
  retrievalSummary: string | null;
  retrievalDiagnostics: RetrievalDiagnostics;
}) {
  const t = useTranslations("chat.trustPanel");
  return (
    <>
      {retrievalSummary ? (
        <div className="space-y-2 px-4 pt-4 md:px-6 md:pt-5">
          <p className="text-app-ink-muted text-xs font-semibold">
            {t("selection.title")}
          </p>
          <p className="text-app-ink text-xs leading-snug">
            {retrievalSummary}
          </p>
          <div className="flex flex-wrap gap-1.5">
            {retrievalDiagnostics?.request_id ? (
              <span className="border-app-border bg-app-surface text-app-accent rounded-md border px-2 py-0.5 text-xs font-medium">
                {t("selection.request", {
                  id: retrievalDiagnostics.request_id,
                })}
              </span>
            ) : null}
            {retrievalDiagnostics?.trace_request_id &&
            retrievalDiagnostics.trace_request_id !==
              retrievalDiagnostics.request_id ? (
              <span className="border-app-border bg-app-surface text-app-accent rounded-md border px-2 py-0.5 text-xs font-medium">
                {t("selection.trace", {
                  id: retrievalDiagnostics.trace_request_id,
                })}
              </span>
            ) : null}
            {retrievalDiagnostics?.search_mode ? (
              <span className="border-app-border bg-app-surface text-app-accent rounded-md border px-2 py-0.5 text-xs font-medium">
                {t("selection.mode", {
                  mode: retrievalDiagnostics.search_mode,
                })}
              </span>
            ) : null}
            {retrievalDiagnostics?.rerank_fallback_used ? (
              <span className="border-app-warning/25 bg-app-warning-soft text-app-warning rounded-md border px-2 py-0.5 text-xs font-medium">
                {t("selection.rerankFallback")}
              </span>
            ) : retrievalDiagnostics?.rerank_applied ? (
              <span className="border-app-success/25 bg-app-success-soft text-app-success rounded-md border px-2 py-0.5 text-xs font-medium">
                {t("selection.rerankOn")}
              </span>
            ) : (
              <span className="border-app-border bg-app-surface text-app-ink-muted rounded-md border px-2 py-0.5 text-xs font-medium">
                {t("selection.rerankOff")}
              </span>
            )}
          </div>
        </div>
      ) : null}
    </>
  );
}
