import { describe, expect, it, vi } from "vitest";

import {
  buildPaginationItems,
  deriveDetailStatus,
  documentSourceIcon,
  documentSourceLabel,
  documentTypeIcon,
  documentTypeIconClass,
  formatDate,
  freshnessBadge,
  parseFreshnessFilter,
  parseOffset,
  parseQualityFilter,
  parseSortBy,
  parseSortOrder,
  parseStatusFilter,
  qualityBadge,
  statusBadge,
  triggerBlobDownload,
  truncateFilename,
} from "./documents-list-format";

describe("filter parsers", () => {
  it("parses status filter with fallbacks", () => {
    expect(parseStatusFilter(null)).toBe("all");
    expect(parseStatusFilter("indexed")).toBe("indexed");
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

describe("formatDate", () => {
  it("formats a date", () => {
    const value = "2026-01-02T03:04:05Z";
    expect(formatDate(value)).toBe(new Date(value).toLocaleString());
  });

  it("returns the raw value when formatting throws", () => {
    const spy = vi
      .spyOn(Date.prototype, "toLocaleString")
      .mockImplementation(() => {
        throw new Error("bad");
      });
    expect(formatDate("x")).toBe("x");
    spy.mockRestore();
  });
});

describe("badge classes", () => {
  it("returns a distinct colour per status", () => {
    const colors: Record<string, string> = {
      indexed: "emerald",
      processing: "blue",
      uploaded: "amber",
      failed: "rose-100",
      quarantined: "orange",
      blocked: "red-100",
      delete_requested: "rose-50",
      deleting: "slate-200",
      deleted: "slate-300",
      retained_by_policy: "yellow",
    };
    for (const [status, color] of Object.entries(colors)) {
      expect(statusBadge(status as never)).toContain(color);
    }
    expect(statusBadge("unknown" as never)).toContain("slate-100");
  });

  it("returns freshness badges", () => {
    const colors: Record<string, string> = {
      trusted: "emerald",
      current: "sky",
      needs_review: "amber",
      stale: "orange",
      expired: "rose",
      archived: "slate-200",
    };
    for (const [status, color] of Object.entries(colors)) {
      expect(freshnessBadge(status as never)).toContain(color);
    }
    expect(freshnessBadge(undefined)).toContain("slate-100");
  });

  it("returns quality badges", () => {
    const colors: Record<string, string> = {
      verified: "emerald",
      reviewed: "sky",
      unreviewed: "amber",
      draft: "violet",
      stale: "orange",
      expired: "rose",
      deprecated: "slate-200",
      archived: "slate-300",
    };
    for (const [status, color] of Object.entries(colors)) {
      expect(qualityBadge(status as never)).toContain(color);
    }
    expect(qualityBadge(null)).toContain("slate-100");
  });
});

describe("document type and source helpers", () => {
  it("maps file types to icons and classes", () => {
    expect(documentTypeIcon("pdf")).toBe("picture_as_pdf");
    expect(documentTypeIcon("docx")).toBe("description");
    expect(documentTypeIcon("txt")).toBe("notes");
    expect(documentTypeIconClass("pdf")).toContain("3525cd");
    expect(documentTypeIconClass("docx")).toContain("505f76");
    expect(documentTypeIconClass("txt")).toContain("7e3000");
  });

  it("truncates long file names while keeping the extension", () => {
    expect(truncateFilename("short.pdf")).toBe("short.pdf");
    const long = `${"a".repeat(40)}.pdf`;
    const out = truncateFilename(long);
    expect(out.endsWith(".pdf")).toBe(true);
    expect(out).toContain("…");
    expect(out.length).toBeLessThanOrEqual(28);
    const noExt = truncateFilename("b".repeat(40));
    expect(noExt).toContain("…");
  });

  it("derives source labels", () => {
    expect(documentSourceLabel("jira", "Custom", "Local")).toBe("Custom");
    expect(documentSourceLabel(null, null, "Local")).toBeNull();
    expect(documentSourceLabel("confluence", null, "Local")).toBe("Confluence");
    expect(documentSourceLabel("upload", undefined, "Local")).toBe("Local");
    expect(documentSourceLabel("some_new_thing", null, "Local")).toBe(
      "some new thing",
    );
  });

  it("derives source icons", () => {
    expect(documentSourceIcon(null)).toBe("upload_file");
    expect(documentSourceIcon("upload")).toBe("upload_file");
    expect(documentSourceIcon("jira")).toBe("bug_report");
    expect(documentSourceIcon("mystery")).toBe("cloud_sync");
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
