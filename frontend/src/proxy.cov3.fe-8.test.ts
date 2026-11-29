import { afterEach, describe, expect, it, vi } from "vitest";
import { NextRequest, NextResponse } from "next/server";

vi.mock("next-intl/middleware", () => ({
  default: () => () => NextResponse.next(),
}));

import { proxy } from "./proxy";
import { LOCALE_COOKIE_NAME } from "./i18n/routing";

function request(path: string, locale?: string): NextRequest {
  const headers = new Headers();
  if (locale) {
    headers.set("cookie", `${LOCALE_COOKIE_NAME}=${locale}`);
  }
  return new NextRequest(new URL(path, "https://app.example.com"), { headers });
}

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("proxy locale cookie on app routes", () => {
  it("does not rewrite a cookie that already holds the resolved locale", () => {
    const response = proxy(request("/dashboard", "de"));
    expect(response.headers.get("set-cookie")).toBeNull();
  });

  it("stores the resolved locale when the cookie is missing", () => {
    const response = proxy(request("/dashboard"));
    expect(response.headers.get("set-cookie")).toContain(
      `${LOCALE_COOKIE_NAME}=en`,
    );
  });
});
