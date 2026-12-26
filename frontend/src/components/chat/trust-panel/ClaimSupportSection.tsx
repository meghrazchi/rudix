import { useTranslations } from "next-intl";

import { claimSupportBadge } from "@/components/chat/trust-panel/trust-badges";
import { pct } from "@/components/chat/trust-panel/trust-format";
import type { TrustPanelCitation } from "@/components/chat/trust-panel/trust-types";
import {
  SectionHeader,
  StatRow,
} from "@/components/chat/trust-panel/TrustPrimitives";
import type { ChatCitationResponse } from "@/lib/api/chat";
import type { AnswerTrustMetadataResponse } from "@/lib/api/trust_metadata";

export function ClaimSupportSection({
  groundedVerification,
  trustCitations,
  onOpenCitation,
}: {
  groundedVerification:
    | AnswerTrustMetadataResponse["grounded_verification"]
    | null;
  trustCitations: TrustPanelCitation[];
  onOpenCitation: (citation: TrustPanelCitation) => void;
}) {
  const t = useTranslations("chat.trustPanel");
  const claimSupportRecords = groundedVerification?.claims ?? [];

  return (
    <>
      {groundedVerification && groundedVerification.claim_count > 0 && (
        <div className="space-y-2 px-4 pt-4 md:px-6 md:pt-5">
          <SectionHeader
            icon="fact_check"
            label={t("claims.title", {
              supported: groundedVerification.supported_count,
              total: groundedVerification.claim_count,
            })}
          />
          <div className="grid grid-cols-2 gap-x-6 gap-y-0.5">
            <StatRow
              label={t("claims.aggregate")}
              value={pct(groundedVerification.aggregate_support_score)}
            />
            <StatRow
              label={t("claims.verificationScore")}
              value={pct(groundedVerification.score)}
            />
            <StatRow
              label={t("claims.supported")}
              value={groundedVerification.supported_count}
            />
            <StatRow
              label={t("claims.partial")}
              value={groundedVerification.partially_supported_count}
            />
            <StatRow
              label={t("claims.unsupported")}
              value={groundedVerification.unsupported_count}
            />
            <StatRow
              label={t("claims.unverifiable")}
              value={groundedVerification.unverifiable_count}
            />
          </div>
          <div className="space-y-1.5">
            {claimSupportRecords.length > 0 ? (
              claimSupportRecords.map((claim) => {
                const badge = claimSupportBadge(claim.support_status, t);
                const mappedCitations = claim.citation_indices
                  .map((index) => ({
                    index,
                    citation: trustCitations[index - 1],
                  }))
                  .filter(
                    (
                      item,
                    ): item is {
                      index: number;
                      citation: ChatCitationResponse;
                    } => Boolean(item.citation),
                  );
                return (
                  <div
                    key={`claim-${claim.claim_index}-${claim.claim_text}`}
                    className="border-app-border bg-app-surface rounded-lg border px-3 py-2"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0 flex-1">
                        <p className="text-app-ink text-xs leading-4 font-medium">
                          {claim.claim_text}
                        </p>
                        <div className="mt-1 flex flex-wrap items-center gap-1">
                          <span className={badge.cls}>{badge.label}</span>
                          <span className="text-app-ink-subtle text-xs">
                            {t("claims.claimN", { n: claim.claim_index })}
                          </span>
                          <span className="text-app-ink-subtle text-xs">
                            {t("claims.supportPct", {
                              pct: pct(claim.support_score),
                            })}
                          </span>
                        </div>
                      </div>
                    </div>
                    {mappedCitations.length > 0 ? (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {mappedCitations.map(({ index, citation }) => {
                          const title =
                            citation.source_title ??
                            citation.filename ??
                            t("source");
                          return (
                            <button
                              type="button"
                              key={`${claim.claim_index}-${index}-${citation.document_id}-${citation.chunk_id}`}
                              onClick={() => onOpenCitation(citation)}
                              className="border-app-border bg-app-surface text-app-accent hover:bg-app-subtle rounded-md border px-2 py-0.5 text-xs font-medium transition-colors"
                              aria-label={t("claims.previewAria", {
                                index,
                                claim: claim.claim_index,
                              })}
                              title={title}
                            >
                              {t("claims.sourceN", { index })}
                              {citation.page_number
                                ? ` · ${t("pageShort", { page: citation.page_number })}`
                                : ""}
                            </button>
                          );
                        })}
                      </div>
                    ) : (
                      <p className="text-app-ink-subtle mt-2 text-xs">
                        {t("claims.noMapped")}
                      </p>
                    )}
                  </div>
                );
              })
            ) : (
              <div className="border-app-border bg-app-surface text-app-ink-muted rounded-lg border border-dashed px-3 py-2 text-xs">
                {t("claims.noMapping")}
              </div>
            )}
          </div>
        </div>
      )}
    </>
  );
}
