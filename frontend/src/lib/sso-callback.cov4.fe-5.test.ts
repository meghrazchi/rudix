import { afterEach, describe, expect, it, vi } from "vitest";

import { safeNextPath } from "@/lib/sso-callback";

// The text checks already keep a path on the same origin. These cases cover the
// second line of defence, should the URL parser ever disagree with them.
describe("safeNextPath URL parser backstop", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("falls back when the parser resolves to another origin", () => {
    vi.stubGlobal(
      "URL",
      class {
        origin = "https://evil.example";
      },
    );
    expect(safeNextPath("/documents")).toBe("/dashboard");
  });

  it("falls back when the parser rejects the value", () => {
    vi.stubGlobal(
      "URL",
      class {
        constructor() {
          throw new TypeError("Invalid URL");
        }
      },
    );
    expect(safeNextPath("/documents")).toBe("/dashboard");
  });
});
