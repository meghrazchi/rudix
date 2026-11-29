// @vitest-environment node
import { describe, expect, it } from "vitest";

import { toAbsoluteBrowserHref } from "@/components/chat/chat-citations";
import { replaceSessionParamInUrl } from "@/components/chat/chat-session-utils";

describe("toAbsoluteBrowserHref without a window", () => {
  it("returns the href unchanged during server rendering", () => {
    expect(typeof window).toBe("undefined");
    expect(toAbsoluteBrowserHref("/documents/1")).toBe("/documents/1");
  });

  it("does not touch the URL during server rendering", () => {
    expect(() => replaceSessionParamInUrl("s-1")).not.toThrow();
  });
});
