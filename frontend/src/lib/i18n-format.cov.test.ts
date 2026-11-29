import { afterEach, describe, expect, it, vi } from "vitest";

import {
  buildHreflangAlternates,
  formatDate,
  formatDateTime,
  formatFileSize,
  formatNumber,
  formatPercent,
  formatRelativeTime,
  getHtmlLang,
} from "@/lib/i18n-format";

afterEach(() => {
  vi.useRealTimers();
});

describe("i18n-format", () => {
  it("formats dates from Date, string and number inputs", () => {
    const iso = "2024-03-05T12:00:00Z";
    const expected = formatDate(new Date(iso), "en");
    expect(formatDate(iso, "en")).toBe(expected);
    expect(formatDate(new Date(iso).getTime(), "en")).toBe(expected);
    expect(expected).toContain("2024");
    expect(formatDate(iso, "de")).toContain("März");
  });

  it("formatDateTime includes a time component", () => {
    const out = formatDateTime("2024-03-05T15:45:00Z", "de");
    expect(out).toMatch(/\d{2}:\d{2}/);
    expect(out).toContain("2024");
  });

  it("formats relative time across units", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2024-06-01T12:00:00Z"));
    const now = Date.now();
    expect(formatRelativeTime(now - 30_000, "en")).toBe("30 seconds ago");
    expect(formatRelativeTime(now - 5 * 60_000, "en")).toBe("5 minutes ago");
    expect(formatRelativeTime(now + 3 * 3_600_000, "en")).toBe("in 3 hours");
    expect(formatRelativeTime(now - 2 * 86_400_000, "en")).toBe("2 days ago");
  });

  it("falls back to an absolute date after 30 days", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2024-06-01T12:00:00Z"));
    const old = new Date("2024-01-01T12:00:00Z");
    expect(formatRelativeTime(old, "en")).toBe(formatDate(old, "en"));
  });

  it("formats numbers and percents per locale", () => {
    expect(formatNumber(1234.5, "en")).toBe("1,234.5");
    expect(formatNumber(1234.5, "de")).toBe("1.234,5");
    expect(formatNumber(0.5, "en", { style: "percent" })).toBe("50%");
    expect(formatPercent(0.256, "en")).toBe("25.6%");
    expect(formatPercent(0.256, "en", 0)).toBe("26%");
  });

  it("formats file sizes using the largest fitting unit", () => {
    expect(formatFileSize(500, "en")).toBe("500 B");
    expect(formatFileSize(1024, "en")).toBe("1 KB");
    expect(formatFileSize(1536, "en")).toBe("1.5 KB");
    expect(formatFileSize(5 * 1024 ** 2, "en")).toBe("5 MB");
    expect(formatFileSize(2 * 1024 ** 3, "en")).toBe("2 GB");
    expect(formatFileSize(3 * 1024 ** 4, "en")).toBe("3 TB");
  });

  it("maps locales to html lang tags", () => {
    expect(getHtmlLang("en")).toBe("en-US");
    expect(getHtmlLang("de")).toBe("de-DE");
    expect(getHtmlLang("es")).toBe("es-ES");
    expect(getHtmlLang("fr")).toBe("fr-FR");
    expect(getHtmlLang("ar")).toBe("ar");
    expect(getHtmlLang("fa")).toBe("fa");
  });

  it("builds hreflang alternates with x-default", () => {
    const alts = buildHreflangAlternates("/pricing", "https://x.test");
    expect(alts).toHaveLength(7);
    expect(alts.at(-1)).toEqual({
      hreflang: "x-default",
      href: "https://x.test/pricing",
    });
    expect(alts.map((a) => a.hreflang)).toContain("de-DE");
    expect(alts.every((a) => a.href === "https://x.test/pricing")).toBe(true);
  });
});
