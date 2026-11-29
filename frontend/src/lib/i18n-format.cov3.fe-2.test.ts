import { describe, expect, it } from "vitest";

import { formatDateTime } from "@/lib/i18n-format";

describe("formatDateTime input types", () => {
  it("formats a Date object like its string and epoch forms", () => {
    const iso = "2026-03-05T12:30:00Z";
    const fromDate = formatDateTime(new Date(iso), "en");

    expect(fromDate).toContain("2026");
    expect(fromDate).toBe(formatDateTime(iso, "en"));
    expect(fromDate).toBe(formatDateTime(new Date(iso).getTime(), "en"));
  });
});
