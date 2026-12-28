// @vitest-environment node
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  countColors,
  currentCounts,
  findRaised,
  readBaseline,
  runCli,
} from "./check-app-colors.mjs";

afterEach(() => vi.restoreAllMocks());

describe("countColors", () => {
  it("counts hex values, palette classes and colour functions", () => {
    expect(
      countColors(
        `<p className="hover:bg-slate-100 text-[#2a2640] bg-white" style={{ color: "#fff" }} />
         <i className="shadow-[rgba(0,0,0,0.1)]" />`,
      ),
    ).toBe(5);
  });

  it("leaves tokens, anchors, entities and other classes alone", () => {
    expect(
      countColors(
        `<a href="/docs#add" className="bg-app-surface text-app-ink border-2">&#1234; #section</a>`,
      ),
    ).toBe(0);
  });
});

describe("baseline", () => {
  it("holds for the current sources: no file gained a hard-coded colour", () => {
    expect(findRaised(currentCounts(), readBaseline())).toEqual([]);
  });

  it("names new files and files that gained colours", () => {
    expect(findRaised({ a: 2, b: 1, c: 1 }, { a: 1, c: 1 })).toEqual([
      { file: "a", count: 2, allowed: 1 },
      { file: "b", count: 1, allowed: 0 },
    ]);
  });

  it("reports totals and exits with 0", () => {
    const log = vi.spyOn(console, "log").mockImplementation(() => {});
    expect(runCli([])).toBe(0);
    expect(runCli(["--list"])).toBe(0);
    expect(log).toHaveBeenLastCalledWith(
      expect.stringMatching(/^\d+ hard-coded colours in \d+ files$/),
    );
  });
});
