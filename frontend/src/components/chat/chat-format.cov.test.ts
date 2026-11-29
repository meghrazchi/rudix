import { afterEach, describe, expect, it, vi } from "vitest";

import {
  formatDate,
  formatScore,
  formatScorePercent,
  getFileIcon,
  getFileTypeColorClass,
  getFileTypeLabel,
  isPreviewableFile,
  normalizeScorePercent,
  triggerBlobDownload,
} from "@/components/chat/chat-format";

describe("chat-format scores", () => {
  it("formats raw scores", () => {
    expect(formatScore(0.12345)).toBe("0.123");
    expect(formatScore(null)).toBe("N/A");
    expect(formatScore(undefined)).toBe("N/A");
    expect(formatScore(Number.NaN)).toBe("N/A");
  });

  it("normalizes fractions and percentages and clamps", () => {
    expect(normalizeScorePercent(0.5)).toBe(50);
    expect(normalizeScorePercent(1)).toBe(100);
    expect(normalizeScorePercent(42)).toBe(42);
    expect(normalizeScorePercent(250)).toBe(100);
    expect(normalizeScorePercent(-0.4)).toBe(0);
    expect(normalizeScorePercent(null)).toBeNull();
    expect(normalizeScorePercent(Number.NaN)).toBeNull();
    expect(formatScorePercent(0.256)).toBe("25.6%");
    expect(formatScorePercent(undefined)).toBe("N/A");
  });

  it("formats valid dates and renders invalid ones as Invalid Date", () => {
    expect(formatDate("2026-06-01T00:00:00Z")).toContain("2026");
    expect(formatDate("garbage")).toBe("Invalid Date");
  });
});

describe("chat-format file helpers", () => {
  it("maps extensions to icons", () => {
    const icon = getFileIcon;
    expect(icon(null)).toBe("draft");
    expect(icon("a.PDF")).toBe("picture_as_pdf");
    expect(icon("a.docx")).toBe("description");
    expect(icon("a.md")).toBe("text_snippet");
    expect(icon("a.xls")).toBe("table_chart");
    expect(icon("a.csv")).toBe("dataset");
    expect(icon("a.webp")).toBe("image");
    expect(icon("a.mov")).toBe("videocam");
    expect(icon("a.mp3")).toBe("audio_file");
    expect(icon("a.gz")).toBe("folder_zip");
    expect(icon("a.yml")).toBe("data_object");
    expect(icon("a.py")).toBe("code");
    expect(icon("a.ppt")).toBe("slideshow");
    expect(icon("a.unknown")).toBe("draft");
  });

  it("labels, colors and previewability", () => {
    expect(getFileTypeLabel(undefined)).toBe("FILE");
    expect(getFileTypeLabel("report.final.pdf")).toBe("PDF");
    expect(getFileTypeColorClass(null)).toBe("text-[#464555]");
    expect(getFileTypeColorClass("a.pdf")).toBe("text-[#3525cd]");
    expect(getFileTypeColorClass("a.txt")).toBe("text-emerald-600");
    expect(getFileTypeColorClass("a.xlsx")).toBe("text-amber-600");
    expect(getFileTypeColorClass("a.zip")).toBe("text-[#464555]");
    expect(isPreviewableFile(null)).toBe(false);
    expect(isPreviewableFile("a.PDF")).toBe(true);
    expect(isPreviewableFile("a.doc")).toBe(true);
    expect(isPreviewableFile("a.txt")).toBe(false);
  });
});

describe("triggerBlobDownload", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("downloads via a temporary anchor and revokes the object URL", () => {
    const create = vi.fn(() => "blob:mock");
    const revoke = vi.fn();
    Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke });
    let attachedOnClick = false;
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        attachedOnClick = document.body.contains(this);
      });
    const blob = new Blob(["x"]);
    triggerBlobDownload(blob, "out.txt");
    expect(create).toHaveBeenCalledWith(blob);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(attachedOnClick).toBe(true);
    const a = clickSpy.mock.contexts[0] as HTMLAnchorElement;
    expect(a.download).toBe("out.txt");
    expect(a.getAttribute("href")).toBe("blob:mock");
    expect(a.rel).toBe("noopener");
    expect(document.body.contains(a)).toBe(false);
    expect(revoke).toHaveBeenCalledWith("blob:mock");
  });
});
