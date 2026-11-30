import { describe, expect, it } from "vitest";

import { utcDayWindow } from "@/lib/utc-day-window";

describe("utcDayWindow", () => {
  it("counts whole UTC days ending today", () => {
    expect(utcDayWindow(7, new Date("2026-11-30T12:00:00Z"))).toEqual({
      from: "2026-11-24",
      to: "2026-11-30",
    });
    expect(utcDayWindow(1, new Date("2026-11-30T23:59:59Z"))).toEqual({
      from: "2026-11-30",
      to: "2026-11-30",
    });
  });

  it("is not shifted by a daylight saving change inside the window", () => {
    // 00:30 UTC is 01:30 in Berlin; 90 days back crosses the 25 October change.
    for (const hour of ["00:30", "01:30", "22:30", "23:30"]) {
      const window = utcDayWindow(90, new Date(`2026-11-30T${hour}:00Z`));
      expect(window).toEqual({ from: "2026-09-02", to: "2026-11-30" });
    }
  });

  it("uses the current time by default", () => {
    const { from, to } = utcDayWindow(30);
    expect((Date.parse(to) - Date.parse(from)) / 86_400_000).toBe(29);
  });
});
