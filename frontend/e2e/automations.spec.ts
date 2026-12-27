import { readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test, type Page, type Route } from "@playwright/test";

import { mockCorsHeaders } from "./support/mock-cors";

const SESSION_STORAGE_KEY = "rudix.session.v1";
const AUTOMATION_ID = "aaaaaaaa-0000-0000-0000-000000000001";
const RUN_ID = "11111111-0000-0000-0000-000000000001";
const RESULT_ID = "22222222-0000-0000-0000-000000000002";
const CHAT_ID = "33333333-0000-0000-0000-000000000003";
const WHEN = "2026-12-20T08:00:00Z";
const NAME = "News of the week";

const session = {
  userId: "e2e-user-automations",
  email: "member@example.com",
  role: "member" as const,
  organizationId: "c8ae2f17-c58e-499e-88bf-e6b0a8648c21",
  organizationName: "Rudix E2E Org",
  accessToken: "e2e-access-token",
  refreshToken: "e2e-refresh-token",
};

type Operation = { parameters?: { in: string; name: string }[] };
const spec = JSON.parse(
  readFileSync(join(__dirname, "..", "openapi.json"), "utf8"),
) as { paths: Record<string, Record<string, Operation>> };

/** Query parameters the real API would not read: a mock must not accept them. */
function unknownParameters(method: string, url: URL): string[] {
  const found = Object.entries(spec.paths).find(
    ([template, operations]) =>
      operations[method.toLowerCase()] &&
      new RegExp(`^${template.replace(/\{[^}]+\}/g, "[^/]+")}$`).test(
        url.pathname,
      ),
  );
  if (!found) return [`no operation for ${method} ${url.pathname}`];
  const known = new Set(
    (found[1][method.toLowerCase()].parameters ?? [])
      .filter((parameter) => parameter.in === "query")
      .map((parameter) => parameter.name),
  );
  return [...url.searchParams.keys()].filter((name) => !known.has(name));
}

const rejected: string[] = [];

type State = { enabled: boolean; created: boolean; read: boolean };

const schedule = {
  kind: "weekly",
  time: "08:00",
  weekday: "monday",
  day: null,
  at_most: "daily",
  timezone: "UTC",
};

const automation = {
  id: AUTOMATION_ID,
  name: NAME,
  recipe_key: "weekly_changes",
  settings: { scope: { mode: "all" } },
  schedule,
  options: {
    email: false,
    notify_when_empty: false,
    answer_language: "auto",
    ends_at: null,
    max_cost_usd: null,
  },
  status: "active",
  pause_reason: null,
  next_run_at: "2026-12-28T08:00:00Z",
  last_run_at: WHEN,
  last_news_at: WHEN,
  last_outcome: "news",
  revision: 1,
  created_at: WHEN,
  unused: false,
};

const summary = (state: State) => ({
  id: RESULT_ID,
  automation: {
    id: AUTOMATION_ID,
    name: NAME,
    recipe_key: "weekly_changes",
  },
  kind: "news",
  created_at: WHEN,
  late: false,
  counts: { new: 1 },
  read: state.read,
});

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    status,
    headers: {
      "content-type": "application/json",
      ...mockCorsHeaders(route.request()),
    },
    body: JSON.stringify(body),
  });
}

async function mockApi(page: Page, state: State) {
  await page.addInitScript(
    ({ key, value }: { key: string; value: string }) => {
      window.localStorage.setItem(key, value);
    },
    { key: SESSION_STORAGE_KEY, value: JSON.stringify(session) },
  );
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const method = request.method();
    const path = new URL(request.url()).pathname.replace(/^\/api\/v1/, "");
    if (method === "OPTIONS") {
      await route.fulfill({ status: 200, headers: mockCorsHeaders(request) });
      return;
    }
    // Only the automation routes: the shell's own calls are not under test.
    if (path.startsWith("/automations")) {
      const unknown = unknownParameters(method, new URL(request.url()));
      if (unknown.length) {
        rejected.push(`${path}: ${unknown.join(",")}`);
        return fulfillJson(route, { detail: "unknown parameter" }, 422);
      }
    }
    if (path === "/feature-flags") {
      return fulfillJson(route, { flags: { automations: state.enabled } });
    }
    if (path === "/automations/gallery") {
      return fulfillJson(route, {
        switch: "on",
        items: [
          {
            recipe_key: "weekly_changes",
            schedules: ["daily", "weekdays", "weekly", "monthly", "manual"],
            default_schedule: schedule,
            default_settings: { scope: { mode: "all" } },
            required: [],
            cost: "low",
          },
        ],
      });
    }
    if (path === "/automations/preview") {
      return fulfillJson(
        route,
        {
          id: RUN_ID,
          automation_id: AUTOMATION_ID,
          kind: "preview",
          status: "queued",
        },
        202,
      );
    }
    if (path === `/automations/runs/${RUN_ID}`) {
      return fulfillJson(route, {
        id: RUN_ID,
        automation_id: AUTOMATION_ID,
        kind: "preview",
        status: "finished",
        outcome: "news",
        result_id: RESULT_ID,
      });
    }
    if (path === "/automations" && method === "POST") {
      if (!request.headers()["idempotency-key"]) {
        rejected.push("no idempotency key");
      }
      state.created = true;
      return fulfillJson(route, automation, 201);
    }
    if (path === "/automations") {
      return fulfillJson(route, {
        items: state.created ? [automation] : [],
        limits: { active: state.created ? 1 : 0, maximum: 10 },
        switch: "on",
      });
    }
    if (path === "/automations/results") {
      return fulfillJson(route, {
        items: state.created ? [summary(state)] : [],
        next_cursor: null,
        unread: state.created && !state.read ? 1 : 0,
      });
    }
    if (path === `/automations/results/${RESULT_ID}`) {
      return fulfillJson(route, {
        ...summary(state),
        parts: [
          {
            type: "list",
            content: {
              group: "new",
              document_id: "d1",
              title: "Travel policy",
              at: WHEN,
              source: null,
            },
          },
        ],
        rating: null,
        can: { rate: true, follow_up: true, edit: true },
      });
    }
    if (path === `/automations/results/${RESULT_ID}/read`) {
      state.read = true;
      await route.fulfill({ status: 204, headers: mockCorsHeaders(request) });
      return;
    }
    if (path === `/automations/results/${RESULT_ID}/follow-up`) {
      return fulfillJson(route, {
        chat_session_id: CHAT_ID,
        scope: { mode: "all" },
      });
    }
    await fulfillJson(route, { detail: "not mocked" }, 404);
  });
}

test.describe("Automations", () => {
  test.setTimeout(60_000);
  test.beforeEach(() => {
    rejected.length = 0;
  });
  test.afterEach(() => {
    expect(rejected).toEqual([]);
  });

  test("see a real result, turn it on and find it in the list", async ({
    page,
  }) => {
    await mockApi(page, { enabled: true, created: false, read: false });
    await page.goto("/automations");

    await page.getByRole("button", { name: /What changed/ }).click();
    const card = page.getByRole("dialog");
    await expect(card.getByText(/Every Monday at/)).toBeVisible();
    await card.getByRole("button", { name: "Show preview" }).click();
    await expect(card.getByText("Travel policy")).toBeVisible();
    await card.getByRole("button", { name: "Turn on", exact: true }).click();

    await expect(page.getByRole("dialog", { name: "It is on" })).toBeVisible();
    await page.getByRole("button", { name: "See my automations" }).click();
    await expect(page).toHaveURL(/\/automations\?tab=mine$/);
    await expect(
      page.getByRole("button", { name: NAME, exact: true }),
    ).toBeVisible();
  });

  test("open a result from a link and ask a follow-up", async ({ page }) => {
    await mockApi(page, { enabled: true, created: true, read: false });
    const read = page.waitForRequest((request) =>
      request.url().endsWith(`/results/${RESULT_ID}/read`),
    );
    await page.goto(`/automations?result=${RESULT_ID}`);

    const result = page.getByRole("dialog", { name: NAME });
    await expect(result.getByText("Travel policy")).toBeVisible();
    await read;
    await result.getByRole("button", { name: "Ask a follow-up" }).click();
    await expect(page).toHaveURL(new RegExp(`session_id=${CHAT_ID}`));
  });

  test("fits a phone without scrolling sideways", async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 });
    await mockApi(page, { enabled: true, created: true, read: true });
    await page.goto("/automations?tab=mine");
    await expect(page.getByText(NAME)).toBeVisible();
    const overflow = await page.evaluate(
      () =>
        document.documentElement.scrollWidth -
        document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });

  test("is not in the menu while it is turned off", async ({ page }) => {
    await mockApi(page, { enabled: false, created: false, read: false });
    await page.goto("/automations");
    await expect(
      page.getByText("Automations are not turned on for your organization."),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Automations", exact: true }),
    ).toHaveCount(0);
  });
});
