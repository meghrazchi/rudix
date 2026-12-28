/**
 * Automated accessibility checks (R07 carry-over, 0.9.0 C2).
 *
 * axe-core (WCAG 2.0/2.1 A and AA rules) runs on the main public pages and,
 * with a mocked admin session and API, on the main app pages. A violation of
 * impact "serious" or "critical" fails unless e2e/a11y-allowlist.json lists
 * it (rule, page, selector, reason, follow_up). An allowlist entry that no
 * longer matches a violation fails too, so the list cannot go stale.
 *
 * Packages that add a page add it to PUBLIC_PAGES or APP_PAGES below.
 */
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page, type Route } from "@playwright/test";

import allowlist from "./a11y-allowlist.json";
import { mockCorsHeaders } from "./support/mock-cors";
import {
  installProtectBackend,
  seedProtectSession,
} from "./support/protect-backend";

type AllowlistEntry = {
  rule: string;
  page: string;
  selector: string;
  reason: string;
  follow_up: string;
};

const WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];
const FAILING_IMPACTS = new Set(["serious", "critical"]);

const PUBLIC_PAGES = [
  "/en",
  "/en/product",
  "/en/pricing",
  "/en/security",
  "/en/contact",
  "/en/login",
  "/ar",
  // Added in 0.9.0 (A1).
  "/en/forgot-password",
  "/en/reset-password",
  "/en/verify-email",
];

const APP_PAGES = [
  "/insights",
  "/documents",
  "/chat",
  "/connectors",
  "/automations",
  "/user/profile",
  "/admin",
  // Added in 0.9.0 (C1).
  "/admin/ai/bots",
  "/admin/organization/email",
  "/admin/ai/automations",
];

// Added in 1.9.0 (R19-12). They run with data, so tables, charts, and the open
// drawer are checked too.
const PROTECT_PAGES = [
  "/protect",
  "/protect/issues",
  "/protect/issues/issue-1",
  "/protect/policies",
  "/protect/content",
  "/protect/findings",
  "/protect/scan-policies",
  "/protect/detectors",
  "/protect/settings",
];

const SESSION_STORAGE_KEY = "rudix.session.v1";
const adminSession = {
  userId: "e2e-a11y-admin",
  email: "admin@example.com",
  role: "admin",
  organizationId: "c8ae2f17-c58e-499e-88bf-e6b0a8648c21",
  organizationName: "Rudix E2E Org",
  accessToken: "e2e-access-token",
  refreshToken: "e2e-refresh-token",
};

/**
 * Every API call answers with an empty page (GET) or an empty object, so app
 * pages render their empty states without a backend.
 */
async function installApiMocks(page: Page): Promise<void> {
  await page.route("**/api/v1/**", async (route: Route) => {
    const request = route.request();
    if (request.method() === "OPTIONS") {
      await route.fulfill({ status: 200, headers: mockCorsHeaders(request) });
      return;
    }
    const body =
      request.method() === "GET"
        ? { items: [], total: 0, limit: 20, offset: 0, next_cursor: null }
        : {};
    await route.fulfill({
      status: 200,
      headers: {
        "content-type": "application/json",
        ...mockCorsHeaders(request),
      },
      body: JSON.stringify(body),
    });
  });
}

function entriesFor(pagePath: string): AllowlistEntry[] {
  return (allowlist as AllowlistEntry[]).filter(
    (entry) => entry.page === pagePath,
  );
}

async function audit(page: Page, pagePath: string): Promise<void> {
  await page.waitForLoadState("networkidle");
  await expect(page.locator("main").first()).toBeVisible();
  const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();

  const entries = entriesFor(pagePath);
  const used = new Set<AllowlistEntry>();
  const failures: string[] = [];
  for (const violation of results.violations) {
    if (!FAILING_IMPACTS.has(violation.impact ?? "")) continue;
    for (const node of violation.nodes) {
      const selector = node.target.join(" ");
      const entry = entries.find(
        (candidate) =>
          candidate.rule === violation.id && candidate.selector === selector,
      );
      if (entry) {
        used.add(entry);
        continue;
      }
      failures.push(
        `${violation.id} (${violation.impact}) at ${selector}: ${violation.help}`,
      );
    }
  }
  const stale = entries
    .filter((entry) => !used.has(entry))
    .map((entry) => `${entry.rule} at ${entry.selector}`);

  if (failures.length > 0 || stale.length > 0) {
    // Full detail for triage (selector, HTML, impact) in the test report.
    await test.info().attach("axe-violations.json", {
      contentType: "application/json",
      body: JSON.stringify(
        results.violations.map((violation) => ({
          id: violation.id,
          impact: violation.impact,
          nodes: violation.nodes.map((node) => ({
            target: node.target.join(" "),
            html: node.html.slice(0, 300),
            summary: node.failureSummary,
          })),
        })),
        null,
        2,
      ),
    });
  }
  expect(failures, `axe violations on ${pagePath}`).toEqual([]);
  expect(stale, `stale allowlist entries for ${pagePath}`).toEqual([]);
}

test.describe("accessibility: public pages", () => {
  for (const pagePath of PUBLIC_PAGES) {
    test(`axe finds no serious or critical issue on ${pagePath}`, async ({
      page,
    }) => {
      await page.goto(pagePath);
      await audit(page, pagePath);
    });
  }
});

test.describe("accessibility: app pages", () => {
  for (const pagePath of APP_PAGES) {
    test(`axe finds no serious or critical issue on ${pagePath}`, async ({
      page,
    }) => {
      await installApiMocks(page);
      await page.goto(pagePath);
      await page.evaluate(
        ({ key, value }) =>
          window.localStorage.setItem(key, JSON.stringify(value)),
        { key: SESSION_STORAGE_KEY, value: adminSession },
      );
      await page.goto(pagePath);
      await audit(page, pagePath);
    });
  }
});

test.describe("accessibility: AI Protect", () => {
  for (const pagePath of PROTECT_PAGES) {
    test(`axe finds no serious or critical issue on ${pagePath}`, async ({
      page,
    }) => {
      await installProtectBackend(page);
      await seedProtectSession(page);
      await page.goto(pagePath);
      // The data is there: a list page shows its table, the others a section.
      await expect(
        page
          .getByRole("heading", { level: 2 })
          .or(page.getByRole("table"))
          .first(),
      ).toBeVisible();
      await audit(page, pagePath);
    });
  }

  test("axe finds no serious or critical issue in the policy form", async ({
    page,
  }) => {
    await installProtectBackend(page);
    await seedProtectSession(page);
    await page.goto("/protect/policies");
    await page.getByRole("button", { name: "New policy" }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await audit(page, "/protect/policies");
  });
});

test("every allowlist entry names a listed page and gives a reason", () => {
  const pages = new Set([...PUBLIC_PAGES, ...APP_PAGES, ...PROTECT_PAGES]);
  for (const entry of allowlist as AllowlistEntry[]) {
    expect(pages.has(entry.page), entry.page).toBe(true);
    expect(entry.rule).toBeTruthy();
    expect(entry.selector).toBeTruthy();
    expect(entry.reason.length).toBeGreaterThan(10);
    expect(entry.follow_up.length).toBeGreaterThan(3);
  }
});
