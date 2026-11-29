import { afterEach, describe, expect, it, vi } from "vitest";

import { formatDateTime } from "@/components/evaluations/evaluation-view-model";

describe("formatDateTime fallback", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("returns the raw value when the locale formatter throws", () => {
    vi.spyOn(Date.prototype, "toLocaleString").mockImplementation(() => {
      throw new RangeError("bad locale");
    });
    expect(formatDateTime("2026-06-01T00:00:00Z")).toBe("2026-06-01T00:00:00Z");
  });

  it("returns N/A for empty and undefined input", () => {
    expect(formatDateTime("")).toBe("N/A");
    expect(formatDateTime(undefined)).toBe("N/A");
  });
});
