import { describe, expect, it } from "vitest";

import {
  buildCitationDocumentHref,
  citationCopyText,
  citationDisplayTitle,
  citationFreshnessLabel,
  citationIndexesByFile,
  citationProviderLabel,
  citedFileCount,
  getCitationSourceHref,
  isExternalHref,
} from "@/components/chat/chat-citations";

function cit(over: Record<string, unknown> = {}) {
  return { document_id: "doc/1", ...over } as never;
}

describe("citation basics", () => {
  it("builds titles and copy text", () => {
    expect(
      citationDisplayTitle(cit({ source_title: "T", filename: "f" }), "x"),
    ).toBe("T");
    expect(citationDisplayTitle(cit({ filename: "f.pdf" }), "x")).toBe("f.pdf");
    expect(citationDisplayTitle(cit(), "fallback")).toBe("fallback");
    expect(
      citationCopyText(cit({ text_snippet: " snip " }), "Doc", "Page 4"),
    ).toBe('"snip"\nDoc, Page 4');
    expect(citationCopyText(cit(), "Doc", null)).toBe("Doc");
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
    expect(getCitationSourceHref(cit(), "s1")).toBe(
      "/documents/doc%2F1?back=%2Fchat%3Fsession_id%3Ds1",
    );
  });

  it("detects external hrefs", () => {
    expect(isExternalHref("HTTPS://x.com")).toBe(true);
    expect(isExternalHref("http://x")).toBe(true);
    expect(isExternalHref("/documents/1")).toBe(false);
    expect(isExternalHref("ftp://x")).toBe(false);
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

  it("finds the first citation of each file, in the order of the list", () => {
    const list = [
      cit({ document_id: "a" }),
      cit({ document_id: "b" }),
      cit({ document_id: "a" }),
    ];
    expect(citationIndexesByFile(list, ["b", "a", "b", "gone"])).toEqual([
      0, 1,
    ]);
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
