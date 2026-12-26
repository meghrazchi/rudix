import { describe, expect, it } from "vitest";

import {
  isActiveRun,
  percent,
  record,
  records,
  score,
  text,
  usd,
} from "./run-format";

describe("run format", () => {
  it("formats numbers and reads unknown values safely", () => {
    expect(isActiveRun(undefined)).toBe(false);
    expect(isActiveRun("queued")).toBe(true);
    expect([percent(1, 0), percent(1, 4), percent(9, 3)]).toEqual([0, 25, 100]);
    expect([score(NaN), score("1"), score(1)]).toEqual(["-", "-", "1.000"]);
    expect([usd(null), usd(1)]).toEqual(["-", "$1.0000"]);
    expect([record(null), record([1]), record({ a: 1 })]).toEqual([
      {},
      {},
      { a: 1 },
    ]);
    expect([records(1), records([1])]).toEqual([[], [{}]]);
    expect([text(1), text("a")]).toEqual(["", "a"]);
  });
});
