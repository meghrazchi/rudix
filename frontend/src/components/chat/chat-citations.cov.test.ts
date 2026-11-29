import { describe, expect, it } from "vitest";

import {
  buildCitationDocumentHref,
  buildCitationExcerptParts,
  citationCopyText,
  citationDisplayTitle,
  citationFreshnessLabel,
  citationOrdinal,
  citationProviderLabel,
  conflictStatusLabel,
  getCitationScore,
  getCitationSourceHref,
  isExternalHref,
  splitMeaningfulCitationPhrase,
  splitSentences,
  toAbsoluteBrowserHref,
} from "@/components/chat/chat-citations";

function cit(over: Record<string, unknown> = {}) {
  return { document_id: "doc/1", ...over } as never;
}

describe("citation basics", () => {
  it("picks the best available score", () => {
    expect(
      getCitationScore(cit({ rerank_score: 0.9, similarity_score: 0.5 })),
    ).toBe(0.9);
    expect(getCitationScore(cit({ similarity_score: 0.5, score: 0.1 }))).toBe(
      0.5,
    );
    expect(getCitationScore(cit({ score: 0.1 }))).toBe(0.1);
    expect(getCitationScore(cit())).toBeNull();
  });

  it("builds ordinals, titles and copy text", () => {
    expect(citationOrdinal(0)).toBe("CIT-01");
    expect(citationOrdinal(11)).toBe("CIT-12");
    expect(
      citationDisplayTitle(cit({ source_title: "T", filename: "f" }), "x"),
    ).toBe("T");
    expect(citationDisplayTitle(cit({ filename: "f.pdf" }), "x")).toBe("f.pdf");
    expect(citationDisplayTitle(cit(), "fallback")).toBe("fallback");
    expect(
      citationCopyText(
        cit({ page_number: 4, text_snippet: "snip" }),
        "Source 1",
        "Doc",
      ),
    ).toBe("Source 1: Doc\nPage: 4\nExcerpt: snip");
    expect(citationCopyText(cit(), "Source 1", "Doc")).toBe("Source 1: Doc");
  });

  it("labels providers and conflict statuses", () => {
    expect(
      citationProviderLabel(
        cit({ source_provider_label: "Drive", source_provider: "gdrive" }),
      ),
    ).toBe("Drive");
    expect(citationProviderLabel(cit({ source_provider: "gdrive" }))).toBe(
      "gdrive",
    );
    expect(citationProviderLabel(cit())).toBeNull();
    expect(conflictStatusLabel("preferred")).toBe("Preferred");
    expect(conflictStatusLabel("conflicting")).toBe("Conflicting");
    expect(conflictStatusLabel("neutral")).toBeNull();
    expect(conflictStatusLabel(undefined)).toBeNull();
  });
});

describe("citation links", () => {
  it("builds document hrefs with chunk, page and back params", () => {
    expect(
      buildCitationDocumentHref(cit({ chunk_id: "c 1", page_number: 0 })),
    ).toBe("/documents/doc%2F1?chunk_id=c+1&page=0&back=%2Fchat");
    expect(buildCitationDocumentHref(cit())).toBe(
      "/documents/doc%2F1?back=%2Fchat",
    );
  });

  it("prefers deep links, then source urls, then the document page", () => {
    expect(
      getCitationSourceHref(
        cit({ source_deep_link: "https://a", source_url: "https://b" }),
      ),
    ).toBe("https://a");
    expect(getCitationSourceHref(cit({ source_url: "https://b" }))).toBe(
      "https://b",
    );
    expect(getCitationSourceHref(cit())).toBe(
      "/documents/doc%2F1?back=%2Fchat",
    );
  });

  it("detects external hrefs and absolutizes relative ones", () => {
    expect(isExternalHref("HTTPS://x.com")).toBe(true);
    expect(isExternalHref("http://x")).toBe(true);
    expect(isExternalHref("/documents/1")).toBe(false);
    expect(isExternalHref("ftp://x")).toBe(false);
    expect(toAbsoluteBrowserHref("/documents/1")).toBe(
      `${window.location.origin}/documents/1`,
    );
    expect(toAbsoluteBrowserHref("https://x.com/a")).toBe("https://x.com/a");
  });
});

describe("excerpt splitting", () => {
  it("splits sentences and falls back to the whole trimmed value", () => {
    expect(splitSentences("One. Two! Three? Tail")).toEqual([
      "One.",
      "Two!",
      "Three?",
      "Tail",
    ]);
    expect(splitSentences("  ")).toEqual([""]);
  });

  it("highlights the whole phrase when it contains a date, number or quote", () => {
    for (const phrase of [
      "Signed in March 2021 by all parties",
      "Revenue grew in 2020 considerably over time",
      "Growth was 12.5% across regions this year",
      'The clause says "no refunds" in plain text',
      "The clause says 'no refunds' in plain text",
    ]) {
      expect(splitMeaningfulCitationPhrase(phrase)).toEqual({
        before: "",
        highlighted: phrase,
        after: "",
      });
    }
  });

  it("highlights short phrases entirely and the middle of long ones", () => {
    expect(splitMeaningfulCitationPhrase("  few   words here ")).toEqual({
      before: "",
      highlighted: "few words here",
      after: "",
    });
    expect(
      splitMeaningfulCitationPhrase("alpha beta gamma delta epsilon zeta"),
    ).toEqual({
      before: "alpha",
      highlighted: "beta gamma delta",
      after: "epsilon zeta",
    });
    const long = Array.from({ length: 40 }, (_, i) => `w${i}`).join(" ");
    const parts = splitMeaningfulCitationPhrase(long);
    expect(parts.highlighted.split(" ")).toHaveLength(6);
    expect(`${parts.before} ${parts.highlighted} ${parts.after}`).toBe(long);
  });

  it("builds excerpt parts for single and multi-sentence text", () => {
    expect(
      buildCitationExcerptParts("alpha beta gamma delta epsilon zeta"),
    ).toEqual({
      before: "",
      highlightedPrefix: "alpha",
      highlighted: "beta gamma delta",
      highlightedSuffix: "epsilon zeta",
      after: "",
    });
    const multi = buildCitationExcerptParts(
      "First one. Second one here. Third has 5 items. Fourth one. Fifth one.",
    );
    expect(multi.before).toBe("Second one here.");
    expect(multi.highlighted).toBe("Third has 5 items.");
    expect(multi.after).toBe("Fourth one.");
    const edge = buildCitationExcerptParts("Aa. Bb.", true);
    expect(edge.before).toBe("Aa.");
    expect(edge.highlighted).toBe("Bb.");
    expect(edge.after).toBe("");
  });
});

describe("citationFreshnessLabel", () => {
  it("flags expired, stale, review and archived documents", () => {
    expect(
      citationFreshnessLabel(cit({ doc_expired_warning: true })),
    ).toMatchObject({ label: "Expired" });
    expect(
      citationFreshnessLabel(cit({ doc_review_status: "expired" }))?.className,
    ).toContain("rose");
    expect(
      citationFreshnessLabel(cit({ doc_review_status: "stale" })),
    ).toMatchObject({ label: "Stale" });
    expect(
      citationFreshnessLabel(cit({ doc_review_status: "needs_review" })),
    ).toMatchObject({ label: "Needs review" });
    expect(
      citationFreshnessLabel(cit({ doc_review_status: "archived" })),
    ).toMatchObject({ label: "Archived" });
  });

  it("falls back to humanized status for other values and null for none", () => {
    expect(
      citationFreshnessLabel(cit({ doc_review_status: "fresh_enough" })),
    ).toMatchObject({ label: "fresh enough" });
    expect(
      citationFreshnessLabel(cit({ source_trust_status: "high_trust" })),
    ).toMatchObject({ label: "high trust" });
    expect(citationFreshnessLabel(cit())).toBeNull();
  });
});
