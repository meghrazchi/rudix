import { afterEach, describe, expect, it, vi } from "vitest";

import {
  DEFAULT_FILTERS,
  PAGE_LIMIT,
  categoryLabel,
  formatTimestamp,
  parseNullableNumber,
  severityPillClass,
  statusPillClass,
  trimToNull,
  triggerCsvDownload,
} from "./feedbackReviewShared";

afterEach(() => vi.restoreAllMocks());

describe("feedbackReviewShared", () => {
  it("exposes an all-null default filter set and the page size", () => {
    expect(PAGE_LIMIT).toBe(20);
    expect(Object.values(DEFAULT_FILTERS).every((v) => v === null)).toBe(true);
  });

  it("formats parseable timestamps and returns unparseable ones as-is", () => {
    expect(formatTimestamp("2026-06-01T10:00:00Z")).toBe(
      new Date("2026-06-01T10:00:00Z").toLocaleString(),
    );
    expect(formatTimestamp("not a date")).toBe("not a date");
  });

  it.each([
    ["resolved", "emerald"],
    ["fixed", "emerald"],
    ["converted_to_evaluation", "emerald"],
    ["eval_created", "emerald"],
    ["rejected", "slate"],
    ["duplicate", "slate"],
    ["accepted", "violet"],
    ["needs_document_update", "amber"],
    ["needs_document", "amber"],
    ["needs_prompt_retrieval_fix", "amber"],
    ["triaged", "blue"],
    ["new", "rose"],
  ] as const)("colours the %s status pill with %s", (status, colour) => {
    expect(statusPillClass(status)).toContain(colour);
  });

  it("colours severities", () => {
    expect(severityPillClass("high")).toContain("rose");
    expect(severityPillClass("medium")).toContain("amber");
    expect(severityPillClass("low")).toContain("slate");
  });

  it("humanises categories and dashes empty ones", () => {
    expect(categoryLabel("bad_citation")).toBe("bad citation");
    expect(categoryLabel(null)).toBe("—");
    expect(categoryLabel(undefined)).toBe("—");
    expect(categoryLabel("")).toBe("—");
  });

  it("trims strings to null when blank", () => {
    expect(trimToNull("  x ")).toBe("x");
    expect(trimToNull("   ")).toBeNull();
    expect(trimToNull("")).toBeNull();
    expect(trimToNull(null)).toBeNull();
    expect(trimToNull(undefined)).toBeNull();
  });

  it("parses finite numbers only", () => {
    expect(parseNullableNumber(" 0.5 ")).toBe(0.5);
    expect(parseNullableNumber("abc")).toBeNull();
    expect(parseNullableNumber("Infinity")).toBeNull();
    expect(parseNullableNumber("")).toBeNull();
    expect(parseNullableNumber(null)).toBeNull();
  });

  it("downloads the CSV through a temporary anchor", () => {
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        expect(this.getAttribute("href")).toBe("/api/export.csv");
        expect(this.download).toBe("feedback-review-queue.csv");
        expect(this.rel).toBe("noopener");
        expect(document.body.contains(this)).toBe(true);
      });
    triggerCsvDownload("/api/export.csv");
    expect(click).toHaveBeenCalledTimes(1);
    expect(document.querySelector("a[download]")).toBeNull();
  });
});
