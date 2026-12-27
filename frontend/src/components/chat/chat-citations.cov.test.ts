import { describe, expect, it } from "vitest";

import {
  buildCitationDocumentHref,
  citationCopyText,
  citationDisplayTitle,
  citationFreshnessLabel,
  citationOrdinal,
  citationProviderLabel,
  citedFileCount,
  getCitationScore,
  getCitationSourceHref,
  isExternalHref,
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

describe("places of a citation", () => {
  it("counts files, not citations", () => {
    expect(citedFileCount([])).toBe(0);
    expect(
      citedFileCount([
        cit({ document_id: "a" }),
        cit({ document_id: "b" }),
        cit({ document_id: "a" }),
      ]),
    ).toBe(2);
  });

  it("links to the exact offsets, only when both are known", () => {
    expect(
      buildCitationDocumentHref(cit({ start_offset: 0, end_offset: 9 })),
    ).toContain("start=0&end=9");
    expect(buildCitationDocumentHref(cit({ start_offset: 4 }))).not.toContain(
      "start=",
    );
  });

  it("copies the section of a file without pages", () => {
    expect(
      citationCopyText(cit({ source_section: "Leave" }), "CIT-01", "Policy"),
    ).toBe("CIT-01: Policy\nSection: Leave");
  });
});

describe("citationFreshnessLabel", () => {
  it("flags expired, stale, review and archived documents", () => {
    expect(
      citationFreshnessLabel(cit({ doc_expired_warning: true })),
    ).toMatchObject({ label: "Expired" });
    expect(
      citationFreshnessLabel(cit({ doc_review_status: "expired" }))?.problem,
    ).toBe("danger");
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
