import { afterEach, describe, expect, it, vi } from "vitest";

import { readCheckoutReturn } from "@/components/settings/billing/redirect";

describe("readCheckoutReturn", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    window.history.replaceState(null, "", "/");
  });

  it.each([
    ["?checkout=success", "success"],
    ["?checkout=cancel", "cancel"],
    ["?checkout=other", null],
    ["", null],
  ])("reads %s as %s", (query, expected) => {
    window.history.replaceState(null, "", `/settings${query}`);
    expect(readCheckoutReturn()).toBe(expected);
  });

  it("is null during server rendering", () => {
    window.history.replaceState(null, "", "/settings?checkout=success");
    vi.stubGlobal("window", undefined);
    expect(readCheckoutReturn()).toBeNull();
  });
});
