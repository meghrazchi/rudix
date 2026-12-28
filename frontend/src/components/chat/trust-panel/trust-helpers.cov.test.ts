import { createTranslator } from "next-intl";
import { describe, expect, it, vi } from "vitest";

import en from "@/i18n/messages/en.json";
import {
  answerModeBadge,
  claimSupportBadge,
  conflictBadge,
  extractionQualityBadge,
  freshnessBadge,
  ocrBadge,
  processingWarningBadge,
  tableExtractionBadge,
  trustLevelBadge,
  trustStatusBadge,
} from "@/components/chat/trust-panel/trust-badges";
import {
  buildRetrievalSummary,
  confidenceBadgeClass,
  confidenceBarClass,
  fmtDate,
  formatRange,
  joinParts,
  pct,
  queryComplexityLabel,
  reasonImpactIcon,
  score,
} from "@/components/chat/trust-panel/trust-format";
import type { TrustT } from "@/components/chat/trust-panel/trust-types";
import { buildTrustWarnings } from "@/components/chat/trust-panel/trust-warnings";

const t = createTranslator({
  locale: "en",
  messages: en as unknown as typeof en,
  namespace: "chat.trustPanel",
}) as unknown as TrustT;

describe("trust-format helpers", () => {
  it("formats pct and score with N/A for missing or NaN", () => {
    expect(pct(0.1234)).toBe("12.3%");
    expect(pct(null)).toBe("N/A");
    expect(pct(undefined)).toBe("N/A");
    expect(pct(Number.NaN)).toBe("N/A");
    expect(score(0.12345)).toBe("0.123");
    expect(score(null)).toBe("N/A");
    expect(score(Number.NaN)).toBe("N/A");
  });

  it("maps confidence categories to classes", () => {
    expect(confidenceBarClass("high")).toBe("bg-app-success");
    expect(confidenceBarClass("medium")).toBe("bg-app-warning");
    expect(confidenceBarClass("low")).toBe("bg-app-danger");
    expect(confidenceBadgeClass("high")).toContain("app-success");
    expect(confidenceBadgeClass("medium")).toContain("app-warning");
    expect(confidenceBadgeClass("low")).toContain("app-danger");
  });

  it("maps reason impact to icons", () => {
    expect(reasonImpactIcon("positive").icon).toBe("arrow_upward");
    expect(reasonImpactIcon("negative").icon).toBe("arrow_downward");
    expect(reasonImpactIcon("neutral")).toEqual({
      icon: "remove",
      cls: "text-app-ink-subtle",
    });
  });

  it("formats dates and tolerates empty or invalid input", () => {
    expect(fmtDate(null)).toBeNull();
    expect(fmtDate(undefined)).toBeNull();
    expect(fmtDate("")).toBeNull();
    expect(fmtDate("2026-06-18T10:00:00Z")).toMatch(/2026/);
    expect(fmtDate("not a date")).toBe("Invalid Date");
    const spy = vi
      .spyOn(Date.prototype, "toLocaleDateString")
      .mockImplementation(() => {
        throw new RangeError("bad locale");
      });
    expect(fmtDate("2026-06-18T10:00:00Z")).toBeNull();
    spy.mockRestore();
  });

  it("builds retrieval summaries across optional fields", () => {
    const summary = buildRetrievalSummary(
      {
        retrieval_candidate_count: 30,
        retrieval_count: 10,
        selected_count: 2,
        top_k: 0,
        search_mode: null,
        retrieval_profile_name: "p1",
        retrieval_profile_scope: "org",
        rerank_applied: false,
      },
      t,
    );
    expect(summary).toBe(
      "Scope: org · Profile: p1 · 30 candidates reviewed · 2 chunks selected · Mode: vector · reranking was off",
    );
  });

  it("returns unknown complexity labels verbatim and joins parts", () => {
    expect(queryComplexityLabel("weird" as never, t)).toBe("weird");
    expect(joinParts(["a", null, "", undefined, "b"])).toBe("a · b");
    expect(formatRange(undefined, undefined, t)).toBe("N/A");
  });
});

describe("trust-badges", () => {
  it("covers every trust level", () => {
    expect(trustLevelBadge("high", t).icon).toBe("check_circle");
    expect(trustLevelBadge("medium", t).cls).toContain("app-warning");
    expect(trustLevelBadge("warning", t)).toMatchObject({
      icon: "warning",
      label: "Warning",
    });
    expect(trustLevelBadge("not_found", t).icon).toBe("search_off");
    expect(trustLevelBadge("low", t).icon).toBe("error");
  });

  it("covers trust status variants", () => {
    expect(trustStatusBadge(null, t)).toBeNull();
    expect(trustStatusBadge("uploaded", t)).toBeNull();
    expect(trustStatusBadge("trusted", t)?.cls).toContain("app-success");
    expect(trustStatusBadge("stale", t)?.cls).toContain("app-warning");
    expect(trustStatusBadge("revoked", t)?.label).toBe("Revoked");
    expect(trustStatusBadge("deleted", t)?.label).toBe("Deleted");
    expect(trustStatusBadge("custom", t)?.label).toBe("Custom");
  });

  it("covers OCR badge branches", () => {
    expect(ocrBadge("high", false, t)).toBeNull();
    expect(ocrBadge(null, undefined, t)).toBeNull();
    expect(ocrBadge("not_required", false, t)).toBeNull();
    expect(ocrBadge("low", false, t)?.cls).toContain("app-warning");
    expect(ocrBadge("failed", false, t)?.cls).toContain("app-warning");
    expect(ocrBadge("high", true, t)?.cls).toContain("app-warning");
    expect(ocrBadge("medium", false, t)?.cls).toContain("app-ink-muted");
    expect(ocrBadge("other", false, t)).toBeNull();
  });

  it("covers table, extraction, processing and answer-mode badges", () => {
    expect(tableExtractionBadge(false, t)).toBeNull();
    expect(tableExtractionBadge(true, t)?.cls).toContain("app-warning");
    expect(extractionQualityBadge("corrupted", false, t)).toBeNull();
    const labels = ["corrupted", "unsupported", "encrypted", "other"].map(
      (q) => extractionQualityBadge(q, true, t)?.label,
    );
    expect(new Set(labels).size).toBe(4);
    expect(processingWarningBadge(false, t)).toBeNull();
    expect(processingWarningBadge(true, t)?.cls).toContain("app-warning");
    expect(answerModeBadge("guidance", t)?.icon).toBe("tips_and_updates");
    expect(answerModeBadge("grounded", t)).toBeNull();
    expect(answerModeBadge(undefined, t)).toBeNull();
  });

  it("covers freshness badge derivation from warnings and state", () => {
    expect(freshnessBadge(null, false, false, false, false, t)).toBeNull();
    expect(freshnessBadge("current", false, false, false, false, t)).toBeNull();
    expect(freshnessBadge("unknown", false, false, false, false, t)).toBeNull();
    expect(
      freshnessBadge("stale", false, false, false, false, t)?.cls,
    ).toContain("app-warning");
    expect(
      freshnessBadge("expired", false, false, false, false, t)?.cls,
    ).toContain("app-danger");
    expect(
      freshnessBadge("deprecated", false, false, false, false, t)?.cls,
    ).toContain("app-warning");
    expect(
      freshnessBadge("draft", false, false, false, false, t)?.cls,
    ).toContain("app-ink-muted");
    expect(
      freshnessBadge("unreviewed", false, false, false, false, t)?.cls,
    ).toContain("app-warning");
    expect(freshnessBadge("mystery", false, false, false, false, t)).toBeNull();
    // derived from the boolean warnings
    expect(freshnessBadge(null, true, true, false, false, t)?.cls).toContain(
      "app-danger",
    );
    expect(
      freshnessBadge(undefined, true, false, false, false, t)?.cls,
    ).toContain("app-warning");
    expect(freshnessBadge(null, false, false, true, false, t)?.cls).toContain(
      "app-warning",
    );
    expect(freshnessBadge(null, false, false, false, true, t)?.cls).toContain(
      "app-warning",
    );
  });

  it("covers conflict and claim support badges", () => {
    expect(conflictBadge("preferred", t)?.cls).toContain("app-success");
    expect(conflictBadge("conflicting", t)?.cls).toContain("app-danger");
    expect(conflictBadge("neutral", t)).toBeNull();
    expect(conflictBadge(null, t)).toBeNull();
    expect(claimSupportBadge("supported", t).cls).toContain("app-success");
    expect(claimSupportBadge("partially_supported", t).cls).toContain(
      "app-warning",
    );
    expect(claimSupportBadge("unverifiable", t).cls).toContain("app-ink-muted");
    expect(claimSupportBadge("unsupported", t).cls).toContain("app-danger");
    expect(claimSupportBadge("conflicting", t).cls).toContain("app-danger");
    expect(claimSupportBadge("not_enough_evidence", t).cls).toContain(
      "app-danger",
    );
  });
});

describe("buildTrustWarnings branches", () => {
  const base = {
    confidenceCategory: "high" as const,
    citationValidationFailed: false,
    verificationFailed: false,
    sourceFreshnessWarning: false,
    sourceFreshnessWarningReason: null,
    policyDisclaimer: null,
    trustMetadata: null,
    trustCitations: [],
    debug: null,
    t,
  };

  it("returns no warnings for a clean answer", () => {
    expect(buildTrustWarnings(base)).toEqual([]);
  });

  it("uses freshness reasons verbatim, else the reason or default text", () => {
    expect(
      buildTrustWarnings({
        ...base,
        sourceFreshnessWarning: true,
        trustMetadata: {
          freshness: { warning_reasons: ["r1", "r2"] },
        } as never,
      }),
    ).toEqual(["r1", "r2"]);
    expect(
      buildTrustWarnings({
        ...base,
        sourceFreshnessWarning: true,
        sourceFreshnessWarningReason: "custom reason",
      }),
    ).toEqual(["custom reason"]);
    expect(
      buildTrustWarnings({ ...base, sourceFreshnessWarning: true }),
    ).toEqual(["One or more sources may be stale or unreviewed."]);
  });

  it("emits citation-level warnings and evidence-quality fallbacks", () => {
    const warnings = buildTrustWarnings({
      ...base,
      trustCitations: [
        { doc_expired_warning: true },
        { doc_unreviewed_warning: true },
        { doc_deprecated_warning: true },
        { doc_ocr_low_confidence_warning: true },
        { table_low_confidence_warning: true },
        { doc_extraction_warning: true },
        { doc_processing_warning: true },
      ] as never,
    });
    expect(warnings).toHaveLength(7);
  });

  it("uses evidence quality reasons when the record exists", () => {
    expect(
      buildTrustWarnings({
        ...base,
        trustMetadata: {
          evidence_quality: { warning_reasons: ["eq1"] },
        } as never,
        trustCitations: [{ table_low_confidence_warning: true }] as never,
      }),
    ).toEqual(["eq1"]);
  });

  it("flags weak support and unsupported claims without a conflict", () => {
    const warnings = buildTrustWarnings({
      ...base,
      trustMetadata: {
        grounded_verification: {
          claim_count: 5,
          unsupported_count: 1,
          aggregate_support_score: 0.9,
        },
        conflict: { detected: false, agreement_level: "full" },
      } as never,
    });
    expect(warnings).toHaveLength(1);
    expect(warnings[0]).toContain("1/5");
    const weak = buildTrustWarnings({
      ...base,
      trustMetadata: {
        grounded_verification: {
          claim_count: 2,
          unsupported_count: 0,
          aggregate_support_score: 0.2,
        },
      } as never,
    });
    expect(weak).toEqual([
      "Citation support is weak - review the mapped claims.",
    ]);
  });

  it("uses the default conflict text when no summary exists", () => {
    const out = buildTrustWarnings({
      ...base,
      trustMetadata: { conflict: { detected: true } } as never,
    });
    expect(out).toHaveLength(1);
    expect(out[0]).not.toContain("undefined");
  });
});
