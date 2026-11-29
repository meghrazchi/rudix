import { expect, test } from "@playwright/test";

// Public marketing page, public auth page, and an authenticated app route.
for (const path of ["/en", "/login", "/dashboard"]) {
  test(`security headers are present on ${path}`, async ({ request }) => {
    const response = await request.get(path);
    expect(response.status()).toBeLessThan(400);
    const headers = response.headers();

    const csp = headers["content-security-policy-report-only"];
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).toContain("default-src 'self'");
    expect(headers["content-security-policy"]).toBeUndefined();
    expect(headers["x-content-type-options"]).toBe("nosniff");
    expect(headers["referrer-policy"]).toBe("strict-origin-when-cross-origin");
    expect(headers["permissions-policy"]).toContain("camera=()");
    expect(headers["x-frame-options"]).toBe("DENY");
    expect(headers["strict-transport-security"]).toBeUndefined();
  });
}

// R07-11: without NEXT_PUBLIC_SENTRY_DSN (the e2e servers set none) no Sentry
// client is downloaded or contacted. The SDK registers a global carrier
// (__SENTRY__) when it loads, so its absence shows it never loaded.
test("loads no Sentry client and sends nothing when the DSN is unset", async ({
  page,
}) => {
  const sentryRequests: string[] = [];
  page.on("request", (request) => {
    const url = request.url();
    if (/sentry|\/envelope\/?(\?|$)/i.test(url)) sentryRequests.push(url);
  });

  for (const path of ["/en", "/login", "/dashboard"]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
  }
  await page.waitForTimeout(500);

  expect(sentryRequests).toEqual([]);
  expect(await page.evaluate(() => "__SENTRY__" in globalThis)).toBe(false);
});
