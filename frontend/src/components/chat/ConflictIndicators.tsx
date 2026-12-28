"use client";

import { useTranslations } from "next-intl";

import {
  citationDisplayTitle,
  citationIndexesByFile,
} from "@/components/chat/chat-citations";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { TrustT } from "@/components/chat/trust-panel/trust-types";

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

/** Files that disagree, by name; a name opens the sentence in that file. */
export function ConflictWarningCard({
  response,
  onOpen,
}: {
  response: Pick<
    ChatTurn["response"],
    | "agreement_level"
    | "citations"
    | "conflict_detected"
    | "conflict_summary"
    | "conflicting_document_ids"
    | "preferred_document_ids"
  >;
  onOpen: (citationIndex: number) => void;
}) {
  const t = useTranslations("chat.trustPanel");
  const tc = useTranslations("chat.page");
  if (!response.conflict_detected) {
    return null;
  }

  const preferred = response.preferred_document_ids;
  const files = (label: string, ids: string[]) => {
    const indexes = citationIndexesByFile(response.citations, ids);
    return indexes.length > 0 ? (
      <p className="flex flex-wrap gap-x-2 text-sm">
        <span className="text-app-ink-muted">{label}</span>
        {indexes.map((index) => (
          <button
            key={index}
            type="button"
            onClick={() => onOpen(index)}
            className="app-focus text-app-accent rounded text-start break-words hover:underline"
          >
            <bdi>
              {citationDisplayTitle(
                response.citations[index],
                tc("documentFallback"),
              )}
            </bdi>
          </button>
        ))}
      </p>
    ) : null;
  };

  return (
    <div className="border-app-warning text-app-ink mb-4 space-y-1 border-s-2 ps-3">
      <p className="text-sm font-semibold">
        {response.agreement_level === "partial"
          ? t("conflict.partlyDetected")
          : t("conflict.detected")}
      </p>
      {response.conflict_summary ? (
        <p dir="auto" className="text-start text-sm">
          {response.conflict_summary}
        </p>
      ) : null}
      {files(t("conflict.moreReliable"), preferred)}
      {files(
        t("conflict.saysOtherwise"),
        response.conflicting_document_ids.filter(
          (id) => !preferred.includes(id),
        ),
      )}
      {preferred.length === 0 ? (
        <p className="text-app-ink-muted text-sm">
          {t("conflict.noPreferred")}
        </p>
      ) : null}
    </div>
  );
}
