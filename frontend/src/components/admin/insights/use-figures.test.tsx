import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useFigures } from "@/components/admin/insights/use-figures";

const figures = () => renderHook(() => useFigures()).result.current;

describe("useFigures", () => {
  it("judges a change only when a direction is good", () => {
    const { growth } = figures();
    expect(growth(12, 10, "up")).toEqual({
      label: "+20%",
      direction: "up",
      good: true,
    });
    expect(growth(12, 10, "down")?.good).toBe(false);
    expect(growth(8, 10)).toEqual({
      label: "-20%",
      direction: "down",
      good: undefined,
    });
  });

  it("says when nothing changed", () => {
    const { growth, points } = figures();
    expect(growth(10, 10, "up")).toEqual({
      label: "No change",
      direction: "flat",
      good: undefined,
    });
    expect(points(0.901, 0.9, "up")?.label).toBe("No change");
    expect(points(0.5, 0.53)?.label).toBe("-3 points");
  });

  it("compares with nothing when a side is missing", () => {
    const { growth, points } = figures();
    expect(growth(null, 10)).toBeUndefined();
    expect(growth(5, 0)).toBeUndefined();
    expect(points(null, 0.5)).toBeUndefined();
    expect(points(0.5, null)).toBeUndefined();
  });

  it("formats days without a time zone shift", () => {
    expect(figures().day("2026-12-01")).toBe("Dec 1");
  });
});
