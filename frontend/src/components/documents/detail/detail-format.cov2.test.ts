import { afterEach, describe, expect, it, vi } from "vitest";

import {
  formatDate,
  graphTone,
  noChunksMessage,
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

describe("graphTone", () => {
  it("marks only a failed extraction", () => {
    expect(graphTone("failed")).toBe("danger");
    expect(graphTone("completed")).toBe("neutral");
  });
});

describe("timeline step helpers", () => {
  it("returns classes and glyphs per state", () => {
    expect(timelineStepClass("completed")).toContain("bg-app-accent");
    expect(timelineStepClass("active")).toContain("text-app-accent");
    expect(timelineStepClass("failed")).toContain("app-danger");
    expect(timelineStepClass("pending")).toContain("text-app-ink-muted");
    expect(timelineStepGlyph("failed")).toBe("!");
    expect(timelineStepGlyph("pending")).toBe("·");
    expect(timelineStepGlyph("completed")).toBe("✓");
    expect(timelineStepGlyph("active")).toBe("✓");
  });
});
