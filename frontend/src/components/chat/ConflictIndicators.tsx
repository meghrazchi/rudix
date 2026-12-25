"use client";

import { useTranslations } from "next-intl";

import type { TrustT } from "@/components/chat/trust-panel/trust-types";
import type { ChatCitationResponse } from "@/lib/api/chat";

export function agreementLevelLabel(
  level: "full" | "partial" | "conflicting",
  t: TrustT,
): string {
  if (level === "partial") {
    return t("conflict.level.partial");
  }
  if (level === "conflicting") {
    return t("conflict.level.conflicting");
  }
  return t("conflict.level.full");
}

export function agreementLevelClass(
  level: "full" | "partial" | "conflicting",
): string {
  if (level === "conflicting") return "font-medium text-app-danger";
  if (level === "partial") return "font-medium text-app-warning";
  return "font-medium text-app-success";
}

export function ConflictWarningCard({
  conflictDetected,
  agreementLevel,
  conflictSummary,
  preferredDocumentIds,
}: {
  conflictDetected: boolean;
  agreementLevel: "full" | "partial" | "conflicting";
  conflictSummary: string | null;
  preferredDocumentIds: string[];
}) {
  const t = useTranslations("chat.trustPanel");
  if (!conflictDetected) {
    return null;
  }

  return (
    <div className="border-app-danger text-app-ink mb-4 border-s-2 ps-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className={agreementLevelClass(agreementLevel)}>
          {agreementLevelLabel(agreementLevel, t)}
        </span>
        <span className="font-semibold">{t("conflict.detected")}</span>
      </div>
      {conflictSummary ? (
        <p className="mt-1 text-xs leading-snug">{conflictSummary}</p>
      ) : null}
      {preferredDocumentIds.length > 0 ? (
        <p className="mt-1 text-xs leading-snug">
          {t("conflict.preferredIds", {
            ids: preferredDocumentIds.join(", "),
          })}
        </p>
      ) : null}
    </div>
  );
}

export function ConflictSourceComparison({
  conflictDetected,
  agreementLevel,
  conflictSummary,
  preferredDocumentIds,
  citations,
}: {
  conflictDetected: boolean;
  agreementLevel: "full" | "partial" | "conflicting";
  conflictSummary: string | null;
  preferredDocumentIds: string[];
  citations: ChatCitationResponse[];
}) {
  const t = useTranslations("chat.trustPanel");
  if (!conflictDetected) {
    return null;
  }

  return (
    <div className="border-app-danger text-app-ink mb-4 border-s-2 ps-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className={agreementLevelClass(agreementLevel)}>
          {agreementLevelLabel(agreementLevel, t)}
        </span>
        <span className="font-semibold">{t("conflict.comparison")}</span>
      </div>
      {conflictSummary ? (
        <p className="mt-1 text-xs leading-snug">{conflictSummary}</p>
      ) : null}
      <div className="mt-3 grid gap-3 md:grid-cols-2">
        <div>
          <p className="text-app-success mb-2 text-xs font-semibold">
            {t("conflict.preferredSources")}
          </p>
          <div className="space-y-2">
            {citations
              .filter((citation) =>
                preferredDocumentIds.includes(citation.document_id),
              )
              .map((citation, index) => (
                <div
                  key={`preferred:${citation.document_id}:${citation.chunk_id}:${index}`}
                  className="py-1"
                >
                  <div className="mb-1 flex items-center justify-between">
                    <span className="text-app-success text-xs font-semibold">
                      {citation.filename ?? t("conflict.document")}
                    </span>
                    <span className="text-app-success text-xs font-semibold">
                      {t("badge.preferred")}
                    </span>
                  </div>
                  <p className="text-app-ink-muted text-xs leading-snug">
                    {citation.text_snippet ?? t("conflict.noSnippet")}
                  </p>
                </div>
              ))}
          </div>
        </div>
        <div>
          <p className="text-app-danger mb-2 text-xs font-semibold">
            {t("conflict.conflictingSources")}
          </p>
          <div className="space-y-2">
            {citations
              .filter((citation) => citation.conflict_status === "conflicting")
              .map((citation, index) => (
                <div
                  key={`conflicting:${citation.document_id}:${citation.chunk_id}:${index}`}
                  className="py-1"
                >
                  <div className="mb-1 flex items-center justify-between">
                    <span className="text-app-danger text-xs font-semibold">
                      {citation.filename ?? t("conflict.document")}
                    </span>
                    <span className="text-app-danger text-xs font-semibold">
                      {t("badge.conflicting")}
                    </span>
                  </div>
                  <p className="text-app-ink-muted text-xs leading-snug">
                    {citation.text_snippet ?? t("conflict.noSnippet")}
                  </p>
                </div>
              ))}
          </div>
        </div>
      </div>
    </div>
  );
}
