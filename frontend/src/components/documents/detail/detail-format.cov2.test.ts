import { afterEach, describe, expect, it, vi } from "vitest";

import type { DocumentStatus } from "@/lib/api/documents";
import {
  documentTypeIcon,
  formatDate,
  freshnessBadge,
  graphStatusBadge,
  noChunksMessage,
  qualityBadge,
  statusBadge,
  timelineStepClass,
  timelineStepGlyph,
  triggerBlobDownload,
  truncateChunkPreview,
} from "@/components/documents/detail/detail-format";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("formatDate", () => {
  it("returns a dash for empty values", () => {
    expect(formatDate(null)).toBe("-");
    expect(formatDate(undefined)).toBe("-");
    expect(formatDate("")).toBe("-");
  });

  it("formats a valid date with toLocaleString", () => {
    const spy = vi
      .spyOn(Date.prototype, "toLocaleString")
      .mockReturnValue("formatted");
    expect(formatDate("2026-01-02T03:04:05Z")).toBe("formatted");
    expect(spy).toHaveBeenCalled();
  });

  it("falls back to the raw value when formatting throws", () => {
    vi.spyOn(Date.prototype, "toLocaleString").mockImplementation(() => {
      throw new Error("boom");
    });
    expect(formatDate("raw-value")).toBe("raw-value");
  });
});

describe("truncateChunkPreview", () => {
  it("keeps short text", () => {
    expect(truncateChunkPreview("short")).toBe("short");
  });

  it("truncates long text with an ellipsis and trims trailing space", () => {
    const text = `${"a".repeat(419)} ${"b".repeat(50)}`;
    expect(truncateChunkPreview(text)).toBe(`${"a".repeat(419)}…`);
  });
});

describe("noChunksMessage", () => {
  const messages = {
    processing: "P",
    failed: "F",
    deleting: "D",
    default: "X",
  };
  it("maps statuses to messages", () => {
    expect(noChunksMessage("processing", messages)).toBe("P");
    expect(noChunksMessage("uploaded", messages)).toBe("P");
    expect(noChunksMessage("failed", messages)).toBe("F");
    expect(noChunksMessage("deleting", messages)).toBe("D");
    expect(noChunksMessage("deleted", messages)).toBe("D");
    expect(noChunksMessage("indexed", messages)).toBe("X");
  });
});

describe("documentTypeIcon", () => {
  it("maps file types", () => {
    expect(documentTypeIcon("pdf")).toBe("picture_as_pdf");
    expect(documentTypeIcon("docx")).toBe("description");
    expect(documentTypeIcon("txt")).toBe("notes");
  });
});

describe("triggerBlobDownload", () => {
  it("creates, clicks and cleans up an anchor", () => {
    const create = vi.fn(() => "blob:abc");
    const revoke = vi.fn();
    vi.stubGlobal("URL", { createObjectURL: create, revokeObjectURL: revoke });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    triggerBlobDownload(new Blob(["x"]), "file.txt");
    expect(create).toHaveBeenCalled();
    const anchor = click.mock.contexts[0] as HTMLAnchorElement;
    expect(anchor.download).toBe("file.txt");
    expect(anchor.rel).toBe("noopener");
    expect(document.body.contains(anchor)).toBe(false);
    expect(revoke).toHaveBeenCalledWith("blob:abc");
  });
});

describe("badge helpers", () => {
  const cases: Array<[(s: string) => string, string, string]> = [
    [(s) => statusBadge(s as DocumentStatus), "indexed", "emerald-100"],
    [(s) => statusBadge(s as DocumentStatus), "processing", "blue-100"],
    [(s) => statusBadge(s as DocumentStatus), "uploaded", "amber-100"],
    [(s) => statusBadge(s as DocumentStatus), "failed", "rose-100"],
    [(s) => statusBadge(s as DocumentStatus), "deleting", "slate-200"],
    [(s) => statusBadge(s as DocumentStatus), "deleted", "slate-300"],
    [(s) => statusBadge(s as DocumentStatus), "other", "slate-100"],
    [freshnessBadge, "trusted", "emerald-100"],
    [freshnessBadge, "current", "sky-100"],
    [freshnessBadge, "needs_review", "amber-100"],
    [freshnessBadge, "stale", "orange-100"],
    [freshnessBadge, "expired", "rose-100"],
    [freshnessBadge, "archived", "slate-200"],
    [freshnessBadge, "unknown", "slate-100"],
    [qualityBadge, "verified", "emerald-100"],
    [qualityBadge, "reviewed", "sky-100"],
    [qualityBadge, "unreviewed", "amber-100"],
    [qualityBadge, "draft", "violet-100"],
    [qualityBadge, "stale", "orange-100"],
    [qualityBadge, "expired", "rose-100"],
    [qualityBadge, "deprecated", "slate-200"],
    [qualityBadge, "archived", "slate-300"],
    [qualityBadge, "zzz", "slate-100"],
    [graphStatusBadge, "completed", "emerald-100"],
    [graphStatusBadge, "pending", "blue-100"],
    [graphStatusBadge, "extracting", "blue-100"],
    [graphStatusBadge, "failed", "rose-100"],
    [graphStatusBadge, "skipped", "slate-100"],
  ];
  it.each(cases)("%# maps %s to %s", (fn, input, expected) => {
    expect(fn(input)).toContain(expected);
  });

  it("handles null/undefined freshness and quality", () => {
    expect(freshnessBadge(null)).toContain("slate-100");
    expect(qualityBadge(undefined)).toContain("slate-100");
  });
});

describe("timeline step helpers", () => {
  it("returns classes and glyphs per state", () => {
    expect(timelineStepClass("completed")).toContain("#3525cd");
    expect(timelineStepClass("active")).toContain("#4f46e5");
    expect(timelineStepClass("failed")).toContain("rose-300");
    expect(timelineStepClass("pending")).toContain("#d4d1df");
    expect(timelineStepGlyph("failed")).toBe("!");
    expect(timelineStepGlyph("pending")).toBe("·");
    expect(timelineStepGlyph("completed")).toBe("✓");
    expect(timelineStepGlyph("active")).toBe("✓");
  });
});
