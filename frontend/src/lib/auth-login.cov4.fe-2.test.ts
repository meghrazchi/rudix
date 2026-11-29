// @vitest-environment node
import { afterEach, describe, expect, it, vi } from "vitest";

import { getSsoStartHref } from "@/lib/auth-login";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("getSsoStartHref without a window", () => {
  it("resolves a relative SSO URL on the server", () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_SSO_URL", "/sso/start");

    expect(typeof window).toBe("undefined");
    expect(getSsoStartHref("/chat")).toBe("/sso/start?next=%2Fchat");
  });
});
