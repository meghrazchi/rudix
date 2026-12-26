import { useTranslations } from "next-intl";

import { answerModeBadge } from "@/components/chat/trust-panel/trust-badges";
import type { TrustPanelProps } from "@/components/chat/AnswerTrustPanel";
import { trackFeatureEvent } from "@/lib/analytics";
import type { ChatDebugResponse } from "@/lib/api/chat";
import type { AnswerTrustMetadataResponse } from "@/lib/api/trust_metadata";

type DiagnosticsMode = "basic" | "expert";

export function TrustPanelHeader({
  messageId,
  hideHeader,
  showInterpretationDetails,
  diagnosticsMode,
  setDiagnosticsMode,
  answerModeBadgeRecord,
  warnings,
  confidenceScore,
  trustMetadata,
  debug,
  onSaveAsKnowledgeCard,
  onReportIssue,
}: {
  messageId: string;
  hideHeader: boolean;
  showInterpretationDetails: boolean;
  diagnosticsMode: DiagnosticsMode;
  setDiagnosticsMode: (mode: DiagnosticsMode) => void;
  answerModeBadgeRecord: ReturnType<typeof answerModeBadge>;
  warnings: string[];
  confidenceScore: number;
  trustMetadata: AnswerTrustMetadataResponse | null | undefined;
  debug: ChatDebugResponse | null;
  onSaveAsKnowledgeCard: TrustPanelProps["onSaveAsKnowledgeCard"];
  onReportIssue: TrustPanelProps["onReportIssue"];
}) {
  const t = useTranslations("chat.trustPanel");
  return (
    <>
      {hideHeader ? (
        <div className="flex justify-center px-4 pt-4 md:px-6 md:pt-5">
          {showInterpretationDetails ? (
            <div
              className="border-app-border bg-app-surface inline-flex rounded-full border p-0.5 text-xs font-semibold"
              role="tablist"
              aria-label={t("header.modeAria")}
            >
              <button
                type="button"
                role="tab"
                aria-selected={diagnosticsMode === "basic"}
                onClick={() => setDiagnosticsMode("basic")}
                className={`rounded-md px-3.5 py-1.5 transition-colors ${
                  diagnosticsMode === "basic"
                    ? "bg-app-accent text-app-on-accent"
                    : "text-app-ink-muted hover:text-app-accent"
                }`}
              >
                {t("header.basic")}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={diagnosticsMode === "expert"}
                onClick={() => setDiagnosticsMode("expert")}
                className={`rounded-md px-3.5 py-1.5 transition-colors ${
                  diagnosticsMode === "expert"
                    ? "bg-app-accent text-app-on-accent"
                    : "text-app-ink-muted hover:text-app-accent"
                }`}
              >
                {t("header.expert")}
              </button>
            </div>
          ) : null}
        </div>
      ) : (
        <div className="border-app-border bg-app-surface flex items-start justify-between gap-4 border-b px-4 py-4">
          <div className="min-w-0">
            <div className="flex items-center gap-3">
              <span className="bg-app-accent text-app-on-accent flex h-9 w-9 shrink-0 items-center justify-center rounded-lg">
                <span
                  className="material-symbols-outlined text-[18px]"
                  aria-hidden="true"
                  style={{ fontVariationSettings: "'FILL' 1" }}
                >
                  check_circle
                </span>
              </span>
              <div className="min-w-0">
                <p className="text-app-ink-muted text-xs font-semibold">
                  {t("header.answerExplanation")}
                </p>
                <p className="text-app-ink truncate text-sm font-semibold">
                  {t("header.modelView")}
                </p>
              </div>
            </div>
            <p className="text-app-ink-muted mt-2 max-w-2xl text-xs leading-relaxed">
              {t("header.description")}
            </p>
            {answerModeBadgeRecord ? (
              <div className="mt-2">
                <span className={`${answerModeBadgeRecord.cls} inline-flex`}>
                  <span
                    className="material-symbols-outlined text-[10px]"
                    aria-hidden="true"
                  >
                    {answerModeBadgeRecord.icon}
                  </span>
                  {answerModeBadgeRecord.label}
                </span>
              </div>
            ) : null}
          </div>
          <div className="flex items-center gap-2">
            {onSaveAsKnowledgeCard ? (
              <button
                type="button"
                data-testid="trust-panel-save-knowledge-card-btn"
                onClick={onSaveAsKnowledgeCard}
                className="border-app-accent bg-app-accent-soft text-app-accent hover:bg-app-accent-soft focus-visible:ring-app-accent flex items-center gap-1 rounded-lg border px-2 py-1 text-xs font-medium focus-visible:ring-2 focus-visible:outline-none"
                aria-label={t("header.saveAria")}
              >
                <span
                  className="material-symbols-outlined text-[12px]"
                  aria-hidden="true"
                >
                  bookmark_add
                </span>
                {t("header.saveAsCard")}
              </button>
            ) : null}
            {showInterpretationDetails ? (
              <div
                className="border-app-border bg-app-surface inline-flex rounded-full border p-0.5 text-xs font-semibold"
                role="tablist"
                aria-label={t("header.modeAria")}
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={diagnosticsMode === "basic"}
                  onClick={() => setDiagnosticsMode("basic")}
                  className={`rounded-md px-2.5 py-1 transition-colors ${
                    diagnosticsMode === "basic"
                      ? "bg-app-accent text-app-on-accent"
                      : "text-app-ink-muted hover:text-app-accent"
                  }`}
                >
                  {t("header.basic")}
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={diagnosticsMode === "expert"}
                  onClick={() => setDiagnosticsMode("expert")}
                  className={`rounded-md px-2.5 py-1 transition-colors ${
                    diagnosticsMode === "expert"
                      ? "bg-app-accent text-app-on-accent"
                      : "text-app-ink-muted hover:text-app-accent"
                  }`}
                >
                  {t("header.expert")}
                </button>
              </div>
            ) : null}
            {onReportIssue ? (
              <button
                type="button"
                data-testid="trust-panel-report-issue-btn"
                onClick={() => {
                  void trackFeatureEvent(
                    "feature.chat.trust_panel_feedback_submitted",
                    {
                      surface: "app",
                      route: "/chat",
                      pageKey: "chat",
                      featureArea: "chat",
                      entityId: messageId,
                      count: warnings.length,
                    },
                  );
                  onReportIssue({
                    warnings,
                    traceId:
                      trustMetadata?.retrieval.trace_request_id ??
                      debug?.trace_request_id ??
                      null,
                    trustScore: confidenceScore,
                    trustLevel: trustMetadata?.confidence.trust_level ?? null,
                  });
                }}
                className="border-app-danger/25 bg-app-danger-soft text-app-danger hover:bg-app-danger-soft focus-visible:ring-app-danger flex items-center gap-1 rounded-lg border px-2 py-1 text-xs font-medium focus-visible:ring-2 focus-visible:outline-none"
                aria-label={t("header.reportAria")}
              >
                <span
                  className="material-symbols-outlined text-[12px]"
                  aria-hidden="true"
                >
                  flag
                </span>
                {t("header.reportIssue")}
              </button>
            ) : null}
          </div>
        </div>
      )}
    </>
  );
}
