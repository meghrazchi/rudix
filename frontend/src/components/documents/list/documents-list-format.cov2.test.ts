import { describe, expect, it, vi } from "vitest";

import {
  buildPaginationItems,
  deriveDetailStatus,
  documentSourceLabel,
  freshnessTone,
  parseFreshnessFilter,
  parseOffset,
  parseQualityFilter,
  parseSortBy,
  parseSortOrder,
  parseStatusFilter,
  qualityTone,
  statusTone,
  triggerBlobDownload,
} from "./documents-list-format";

describe("filter parsers", () => {
  it("parses status filter with fallbacks", () => {
    expect(parseStatusFilter(null)).toBe("all");
    expect(parseStatusFilter("indexed")).toBe("indexed");
    expect(parseStatusFilter("infected")).toBe("infected");
    expect(parseStatusFilter("bogus")).toBe("all");
  });

  it("parses freshness filter with fallbacks", () => {
    expect(parseFreshnessFilter(null)).toBe("all");
    expect(parseFreshnessFilter("stale")).toBe("stale");
    expect(parseFreshnessFilter("nope")).toBe("all");
  });

  it("parses quality filter with fallbacks", () => {
    expect(parseQualityFilter(null)).toBe("all");
    expect(parseQualityFilter("verified")).toBe("verified");
    expect(parseQualityFilter("nope")).toBe("all");
  });

  it("parses sort fields", () => {
    expect(parseSortBy("filename")).toBe("filename");
    expect(parseSortBy("updated_at")).toBe("updated_at");
    expect(parseSortBy("status")).toBe("status");
    expect(parseSortBy("zzz")).toBe("created_at");
    expect(parseSortBy(null)).toBe("created_at");
    expect(parseSortOrder("asc")).toBe("asc");
    expect(parseSortOrder("whatever")).toBe("desc");
  });

  it("parses offsets defensively", () => {
    expect(parseOffset(null)).toBe(0);
    expect(parseOffset("40")).toBe(40);
    expect(parseOffset("-5")).toBe(0);
    expect(parseOffset("abc")).toBe(0);
  });
});

describe("state tones", () => {
  it.each([
    ["indexed", "neutral"],
    ["processing", "neutral"],
    ["failed", "danger"],
    ["blocked", "danger"],
    ["quarantined", "warning"],
    ["retained_by_policy", "warning"],
    ["infected", "danger"],
    ["extraction_failed", "danger"],
    ["unsupported", "warning"],
    ["pending_scan", "neutral"],
  ] as const)("marks status %s as %s", (status, tone) => {
    expect(statusTone(status)).toBe(tone);
  });

  it.each([
    ["current", "neutral"],
    [undefined, "neutral"],
    ["expired", "danger"],
    ["stale", "warning"],
    ["needs_review", "warning"],
  ] as const)("marks freshness %s as %s", (status, tone) => {
    expect(freshnessTone(status)).toBe(tone);
  });

  it.each([
    ["verified", "neutral"],
    [null, "neutral"],
    ["expired", "danger"],
    ["stale", "warning"],
    ["deprecated", "warning"],
  ] as const)("marks quality %s as %s", (status, tone) => {
    expect(qualityTone(status)).toBe(tone);
  });
});

describe("document source label", () => {
  it("derives source labels", () => {
    expect(documentSourceLabel("jira", "Custom", "Local")).toBe("Custom");
    expect(documentSourceLabel(null, null, "Local")).toBeNull();
    expect(documentSourceLabel("confluence", null, "Local")).toBe("Confluence");
    expect(documentSourceLabel("upload", undefined, "Local")).toBe("Local");
    expect(documentSourceLabel("some_new_thing", null, "Local")).toBe(
      "some new thing",
    );
  });
});

describe("pagination and status helpers", () => {
  it("lists every page when there are few", () => {
    expect(buildPaginationItems(1, 3)).toEqual([1, 2, 3]);
  });

  it("collapses long ranges with gaps", () => {
    expect(buildPaginationItems(1, 10)).toEqual([1, 2, null, 10]);
    expect(buildPaginationItems(5, 10)).toEqual([1, null, 4, 5, 6, null, 10]);
    expect(buildPaginationItems(10, 10)).toEqual([1, null, 9, 10]);
  });

  it("prefers live status over the detail status", () => {
    const detail = { status: "processing" } as never;
    expect(deriveDetailStatus(detail, { status: "indexed" } as never)).toBe(
      "indexed",
    );
    expect(deriveDetailStatus(detail, undefined)).toBe("processing");
  });
});

describe("triggerBlobDownload", () => {
  it("clicks a temporary anchor and revokes the object URL", () => {
    const create = vi.fn(() => "blob:abc");
    const revoke = vi.fn();
    Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        expect(this.download).toBe("file.txt");
        expect(this.href).toContain("blob:abc");
        expect(this.rel).toBe("noopener");
      });
    triggerBlobDownload(new Blob(["x"]), "file.txt");
    expect(click).toHaveBeenCalledTimes(1);
    expect(revoke).toHaveBeenCalledWith("blob:abc");
    expect(document.querySelector("a[download]")).toBeNull();
    click.mockRestore();
  });
});
