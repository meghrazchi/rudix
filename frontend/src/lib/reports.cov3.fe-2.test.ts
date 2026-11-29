import { describe, expect, it } from "vitest";

import { findReportSection } from "@/lib/reports";

describe("findReportSection", () => {
  it("returns null for an unknown slug", () => {
    expect(findReportSection("does-not-exist")).toBeNull();
  });

  it("defaults to the overview for a missing or empty slug", () => {
    expect(findReportSection()?.id).toBe("overview");
    expect(findReportSection("")?.id).toBe("overview");
  });
});
