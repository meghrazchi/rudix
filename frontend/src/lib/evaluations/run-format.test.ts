import { describe, expect, it, vi } from "vitest";

import {
  downloadBlob,
  isActiveRun,
  percent,
  record,
  records,
  shortId,
  text,
} from "./run-format";

describe("run format", () => {
  it("formats numbers and reads unknown values safely", () => {
    expect(isActiveRun(undefined)).toBe(false);
    expect(isActiveRun("queued")).toBe(true);
    expect([percent(1, 0), percent(1, 4), percent(9, 3)]).toEqual([0, 25, 100]);
    expect([record(null), record([1]), record({ a: 1 })]).toEqual([
      {},
      {},
      { a: 1 },
    ]);
    expect([records(1), records([1])]).toEqual([[], [{}]]);
    expect([text(1), text("a")]).toEqual(["", "a"]);
    expect(shortId("0123456789")).toBe("01234567");
  });

  it("saves a file under its name and frees the memory", () => {
    const create = vi.fn(() => "blob:report");
    const revoke = vi.fn();
    vi.stubGlobal(
      "URL",
      Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke }),
    );
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    const blob = new Blob(["a"]);
    downloadBlob(blob, "report.csv");
    expect(create).toHaveBeenCalledWith(blob);
    expect(click.mock.contexts[0]).toMatchObject({
      download: "report.csv",
      href: "blob:report",
    });
    expect(revoke).toHaveBeenCalledWith("blob:report");
    click.mockRestore();
    vi.unstubAllGlobals();
  });
});
