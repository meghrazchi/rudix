import type { ChatDebugResponse } from "@/lib/api/chat";
import type { AnswerTrustMetadataResponse } from "@/lib/api/trust_metadata";

import type {
  TrustPanelCitation,
  TrustT,
} from "@/components/chat/trust-panel/trust-types";

type WarningItem = { code: string; count?: number };

const FRESHNESS_KEYS: Record<string, string> = {
  all_excluded_fallback: "warn.allExcluded",
  stale_sources: "warn.freshness.stale_sources",
  unreviewed_sources: "warn.freshness.unreviewed_sources",
  draft_sources: "warn.freshness.draft_sources",
  deprecated_sources: "warn.freshness.deprecated_sources",
  excluded_sources: "warn.freshness.excluded_sources",
};

const EVIDENCE_KEYS: Record<string, string> = {
  table_low_confidence: "warn.tableLow",
  extraction_quality_low: "warn.extractionPoor",
  processing_incomplete: "warn.processingIncomplete",
};

/**
 * The warnings in the reader's language. Snapshots from before the codes, and
 * codes this version does not know, keep the English text of the server.
 */
function warningTexts(
  items: WarningItem[] | undefined,
  reasons: string[],
  keys: Record<string, string>,
  t: TrustT,
): string[] {
  if (items?.length !== reasons.length) return reasons;
  return items.map(({ code, count }, index) =>
    Object.hasOwn(keys, code)
      ? t(keys[code], { count: count ?? 0 })
      : reasons[index],
  );
}

/** Builds the ordered list of warning banners shown at the top of the panel. */
export function buildTrustWarnings({
  confidenceCategory,
  citationValidationFailed,
  verificationFailed,
  sourceFreshnessWarning,
  sourceFreshnessWarningReason,
  sourceFreshnessWarningCode = null,
  policyDisclaimer,
  trustMetadata,
  trustCitations,
  debug,
  t,
}: {
  confidenceCategory: "low" | "medium" | "high";
  citationValidationFailed: boolean;
  verificationFailed: boolean;
  sourceFreshnessWarning: boolean;
  sourceFreshnessWarningReason: string | null;
  sourceFreshnessWarningCode?: string | null;
  policyDisclaimer: string | null;
  trustMetadata: AnswerTrustMetadataResponse | null | undefined;
  trustCitations: TrustPanelCitation[];
  debug: ChatDebugResponse | null;
  t: TrustT;
}): string[] {
  const groundedVerification = trustMetadata?.grounded_verification ?? null;
  const warnings: string[] = [];
  if (confidenceCategory === "low") warnings.push(t("warn.lowConfidence"));
  if (citationValidationFailed) warnings.push(t("warn.citationFailed"));
  if (verificationFailed) warnings.push(t("warn.verificationFailed"));
  if (sourceFreshnessWarning) {
    const freshnessRecord = trustMetadata?.freshness;
    const texts = warningTexts(
      freshnessRecord?.warning_items,
      freshnessRecord?.warning_reasons ?? [],
      FRESHNESS_KEYS,
      t,
    );
    if (texts.length > 0) {
      warnings.push(...texts);
    } else {
      warnings.push(
        sourceFreshnessWarningCode
          ? t("warn.sourcesStale")
          : (sourceFreshnessWarningReason ?? t("warn.sourcesStale")),
      );
    }
    const allExcluded = t("warn.allExcluded");
    if (freshnessRecord?.all_excluded_fallback && !texts.includes(allExcluded))
      warnings.push(allExcluded);
  }
  if (trustCitations.some((c) => c.doc_stale_warning || c.doc_expired_warning))
    warnings.push(t("warn.citedStale"));
  if (
    trustCitations.some(
      (c) => (c as { doc_unreviewed_warning?: boolean }).doc_unreviewed_warning,
    )
  )
    warnings.push(t("warn.citedPending"));
  if (
    trustCitations.some(
      (c) => (c as { doc_deprecated_warning?: boolean }).doc_deprecated_warning,
    )
  )
    warnings.push(t("warn.citedDeprecated"));
  if (trustCitations.some((c) => c.doc_ocr_low_confidence_warning))
    warnings.push(t("warn.citedOcr"));
  // F315 — evidence quality warnings
  const evidenceQuality = trustMetadata?.evidence_quality ?? null;
  if (evidenceQuality) {
    warnings.push(
      ...warningTexts(
        evidenceQuality.warning_items,
        evidenceQuality.warning_reasons,
        EVIDENCE_KEYS,
        t,
      ),
    );
  } else {
    if (
      trustCitations.some(
        (c) =>
          (c as { table_low_confidence_warning?: boolean })
            .table_low_confidence_warning,
      )
    )
      warnings.push(t("warn.tableLow"));
    if (
      trustCitations.some(
        (c) =>
          (c as { doc_extraction_warning?: boolean }).doc_extraction_warning,
      )
    )
      warnings.push(t("warn.extractionPoor"));
    if (
      trustCitations.some(
        (c) =>
          (c as { doc_processing_warning?: boolean }).doc_processing_warning,
      )
    )
      warnings.push(t("warn.processingIncomplete"));
  }
  if (policyDisclaimer) warnings.push(policyDisclaimer);
  const removedClaims = debug?.grounded_verification_removed_count ?? 0;
  if (removedClaims > 0)
    warnings.push(t("warn.removedClaims", { count: removedClaims }));
  if (
    groundedVerification &&
    groundedVerification.claim_count > 0 &&
    groundedVerification.aggregate_support_score < 0.6
  ) {
    warnings.push(t("warn.weakSupport"));
  }
  if (
    groundedVerification &&
    groundedVerification.unsupported_count > 0 &&
    groundedVerification.claim_count > 0
  ) {
    warnings.push(
      t("warn.unsupportedClaims", {
        unsupported: groundedVerification.unsupported_count,
        total: groundedVerification.claim_count,
      }),
    );
  }
  const conflictRecord = trustMetadata?.conflict ?? null;
  if (conflictRecord?.detected) {
    warnings.push(
      conflictRecord.conflict_summary_code === "sources_partly_disagree"
        ? t("warn.conflictPartial")
        : conflictRecord.conflict_summary_code === "sources_disagree"
          ? t("warn.conflictDefault")
          : conflictRecord.conflict_summary
            ? t("warn.conflictSummary", {
                summary: conflictRecord.conflict_summary,
              })
            : t("warn.conflictDefault"),
    );
  } else if (conflictRecord?.agreement_level === "partial") {
    warnings.push(t("warn.conflictPartial"));
  }
  return warnings;
}
