import { describe, expect, it } from "vitest";
import {
  REPORT_SECTIONS,
  canViewReportSection,
  getVisibleReportSections,
} from "@/lib/reports";

describe("report role visibility", () => {
  it("offers normal users no report that the backend refuses them", () => {
    expect(
      getVisibleReportSections("member").map((section) => section.id),
    ).toEqual(["overview"]);
    expect(
      getVisibleReportSections("viewer").map((section) => section.id),
    ).toEqual(["overview"]);
  });

  it("allows reviewers to see answer quality and feedback", () => {
    expect(
      getVisibleReportSections("reviewer").map((section) => section.id),
    ).toEqual(["overview", "answer-quality", "feedback-issues"]);
  });

  it("allows admins and owners to access every report section", () => {
    expect(getVisibleReportSections("admin")).toHaveLength(
      REPORT_SECTIONS.length,
    );
    expect(getVisibleReportSections("owner")).toHaveLength(
      REPORT_SECTIONS.length,
    );
  });

  it("denies direct section access when the role is not allowed", () => {
    const accessReport = REPORT_SECTIONS.find(
      (section) => section.id === "permissions-access",
    )!;
    expect(canViewReportSection("member", accessReport)).toBe(false);
    expect(canViewReportSection("admin", accessReport)).toBe(true);
  });
});
