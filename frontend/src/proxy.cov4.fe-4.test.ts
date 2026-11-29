// @vitest-environment node
import { afterEach, describe, expect, it, vi } from "vitest";
import { NextRequest, NextResponse } from "next/server";

vi.mock("next-intl/middleware", () => ({
  default: () => () => NextResponse.next(),
}));

// Widen the gate to every path so the next-parameter filter is exercised on
// targets the current route list never reaches it with.
vi.mock("./lib/app-route-paths", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./lib/app-route-paths")>()),
  isAuthenticatedAppPath: () => true,
}));

import { proxy } from "./proxy";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("proxy login redirect next filter", () => {
  it.each([
    "https://app.example.com//evil.example.net/path",
    "https://app.example.com/login",
  ])("drops an unsafe next target from %s", (url) => {
    vi.stubEnv("RUDIX_ROUTE_GATE", "enforce");

    const response = proxy(new NextRequest(url));

    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe(
      "https://app.example.com/en/login",
    );
  });
});
