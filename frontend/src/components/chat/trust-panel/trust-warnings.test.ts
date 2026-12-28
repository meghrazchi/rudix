import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import type { TrustT } from "@/components/chat/trust-panel/trust-types";
import { buildTrustWarnings } from "@/components/chat/trust-panel/trust-warnings";
import ar from "@/i18n/messages/ar.json";
import de from "@/i18n/messages/de.json";
import en from "@/i18n/messages/en.json";
import es from "@/i18n/messages/es.json";
import fa from "@/i18n/messages/fa.json";
import fr from "@/i18n/messages/fr.json";

type Input = Parameters<typeof buildTrustWarnings>[0];

function translator(locale: string, messages: unknown): TrustT {
  return createTranslator({
    locale,
    messages: messages as typeof en,
    namespace: "chat.trustPanel",
    onError: (error) => {
      throw error;
    },
  }) as unknown as TrustT;
}

const english = translator("en", en);

function warnings(
  metadata: Record<string, unknown> | null,
  over: Partial<Input> = {},
): string[] {
  return buildTrustWarnings({
    confidenceCategory: "high",
    citationValidationFailed: false,
    verificationFailed: false,
    sourceFreshnessWarning: true,
    sourceFreshnessWarningReason: "English reason.",
    policyDisclaimer: null,
    trustMetadata: metadata as Input["trustMetadata"],
    trustCitations: [],
    debug: null,
    t: english,
    ...over,
  });
}

const FRESHNESS = [
  "all_excluded_fallback",
  "stale_sources",
  "unreviewed_sources",
  "draft_sources",
  "deprecated_sources",
  "excluded_sources",
];
const EVIDENCE = [
  "table_low_confidence",
  "extraction_quality_low",
  "processing_incomplete",
];
const ALL = {
  freshness: {
    all_excluded_fallback: true,
    warning_reasons: FRESHNESS.map((code) => `server ${code}`),
    warning_items: FRESHNESS.map((code) => ({ code, count: 2 })),
  },
  evidence_quality: {
    warning_reasons: EVIDENCE.map((code) => `server ${code}`),
    warning_items: EVIDENCE.map((code) => ({ code, count: 1 })),
  },
  conflict: {
    detected: true,
    conflict_summary: "server conflict",
    conflict_summary_code: "sources_disagree",
  },
};

describe("trust warnings by code", () => {
  it.each(Object.entries({ en, de, es, fr, ar, fa }))(
    "are all written in %s",
    (locale, messages) => {
      const texts = warnings(ALL, { t: translator(locale, messages) });
      expect(texts).toHaveLength(10);
      expect(new Set(texts).size).toBe(10);
      expect(texts.join(" ")).not.toMatch(/server|[{}#]/);
    },
  );

  it("count the sources", () => {
    const one = {
      freshness: {
        warning_reasons: ["x"],
        warning_items: [{ code: "stale_sources", count: 1 }],
      },
    };
    expect(warnings(one)).toEqual([
      "1 cited source may be outdated. Its content has not been reviewed recently.",
    ]);
  });

  it("keep the server text without codes and for a new code", () => {
    expect(
      warnings({
        freshness: { warning_reasons: ["Old text."] },
        evidence_quality: {
          warning_reasons: ["New text."],
          warning_items: [{ code: "toString" }],
        },
        conflict: { detected: true, conflict_summary: "A says 1." },
      }),
    ).toEqual(["Old text.", "New text.", "Source conflict: A says 1."]);
  });

  it("read a code without a count", () => {
    expect(
      warnings({
        freshness: {
          warning_reasons: ["x"],
          warning_items: [{ code: "all_excluded_fallback" }],
        },
      }),
    ).toEqual([en.chat.trustPanel.warn.allExcluded]);
  });

  it("use the code of the general reason", () => {
    expect(warnings(null)).toEqual(["English reason."]);
    expect(
      warnings(null, { sourceFreshnessWarningCode: "sources_not_current" }),
    ).toEqual([en.chat.trustPanel.warn.sourcesStale]);
  });

  it("say when the sources disagree only in part", () => {
    expect(
      warnings(
        {
          conflict: {
            detected: true,
            conflict_summary: "x",
            conflict_summary_code: "sources_partly_disagree",
          },
        },
        { sourceFreshnessWarning: false },
      ),
    ).toEqual([en.chat.trustPanel.warn.conflictPartial]);
  });
});
