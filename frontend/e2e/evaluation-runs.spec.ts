import { readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test, type Page, type Route } from "@playwright/test";

import { mockCorsHeaders } from "./support/mock-cors";

const SESSION_STORAGE_KEY = "rudix.session.v1";
const SET_ID = "aaaaaaaa-0000-0000-0000-000000000001";
const RUN_ID = "11111111-0000-0000-0000-000000000001";
const BASE_ID = "22222222-0000-0000-0000-000000000002";
const WHEN = "2026-12-20T08:00:00Z";

const session = {
  userId: "e2e-user-evaluations",
  email: "admin@example.com",
  role: "admin" as const,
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

type State = { status: string; done: number; started: boolean };

function run(state: State) {
  return {
    evaluation_run_id: RUN_ID,
    evaluation_set_id: SET_ID,
    run_name: "Candidate",
    status: state.status,
    engine: "v2",
    outcome: state.status === "completed" ? "passed" : null,
    config: {},
    summary: {},
    results: { items: [], total: 0 },
    progress: {
      items_total: 4,
      items_done: state.done,
      items_errored: 0,
      targets: [],
    },
    totals: { input_tokens: 10, output_tokens: 5, cost_usd: 0.01 },
    created_at: WHEN,
    updated_at: WHEN,
  };
}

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
    const path = new URL(request.url()).pathname.replace(/^\/api\/v1/, "");
    if (request.method() === "OPTIONS") {
      await route.fulfill({ status: 200, headers: mockCorsHeaders(request) });
      return;
    }
    // Only the evaluation routes: the shell's own calls are not under test.
    if (path.startsWith("/evaluation")) {
      const unknown = unknownParameters(
        request.method(),
        new URL(request.url()),
      );
      if (unknown.length) {
        rejected.push(`${path}: ${unknown.join(",")}`);
        return fulfillJson(route, { detail: "unknown parameter" }, 422);
      }
    }
    if (path === "/evaluation-sets") {
      return fulfillJson(route, {
        items: [{ evaluation_set_id: SET_ID, name: "Policies" }],
        total: 1,
      });
    }
    if (path === `/evaluation-sets/${SET_ID}/versions`) {
      return fulfillJson(route, { items: [] });
    }
    if (path === `/evaluation-sets/${SET_ID}/reference-run`) {
      return fulfillJson(route, { reference_run_id: BASE_ID });
    }
    if (path === "/evaluations/run") {
      state.started = true;
      state.status = "running";
      state.done = 1;
      return fulfillJson(route, { evaluation_run_id: RUN_ID }, 202);
    }
    if (path === "/evaluations/runs") {
      const baseline = {
        ...run({ status: "completed", done: 4, started: true }),
        evaluation_run_id: BASE_ID,
        run_name: "Baseline",
      };
      return fulfillJson(route, {
        items: state.started ? [run(state), baseline] : [baseline],
        total: state.started ? 2 : 1,
      });
    }
    if (path === `/evaluations/runs/${RUN_ID}/cancel`) {
      state.status = "cancelled";
      return fulfillJson(route, {
        evaluation_run_id: RUN_ID,
        status: "cancelled",
      });
    }
    if (path === `/evaluations/runs/${RUN_ID}/items`) {
      return fulfillJson(route, {
        items: [
          {
            item_id: "item-1",
            question: "How many days of leave?",
            status: "scored",
            attempt: 1,
            duration_ms: 20,
            answer_restricted: false,
            result: { generated_answer: "Twenty days.", details: {} },
            reviews: [],
          },
        ],
        next_cursor: null,
      });
    }
    if (path === `/evaluations/runs/${RUN_ID}/comparison`) {
      return fulfillJson(route, {
        reference_run_id: BASE_ID,
        candidate_run_id: RUN_ID,
        comparable: true,
        fingerprint_differences: [],
        items: {},
        metrics: {
          "judge.faithfulness": {
            n: 12,
            reference: 1,
            candidate: 0.5,
            difference: -0.5,
            ci: { low: -0.7, high: -0.3 },
            p_value: 0.001,
            regression: true,
          },
        },
      });
    }
    if (path === `/evaluations/runs/${RUN_ID}/comparison/items`) {
      return fulfillJson(route, {
        items: [
          {
            question_id: "q1",
            question: "How many days of leave?",
            change: "regressed",
            reference_answer: "Twenty days.",
            candidate_answer: "Ten days.",
          },
        ],
        next_after_question_id: null,
      });
    }
    if (path === `/evaluations/runs/${RUN_ID}`) {
      return fulfillJson(route, run(state));
    }
    await fulfillJson(route, { detail: "not mocked" }, 404);
  });
}

test.describe("Evaluation runs", () => {
  // Without a realtime stream the pages poll at the fallback interval (15 s).
  test.setTimeout(90_000);
  test.beforeEach(() => {
    rejected.length = 0;
  });
  test.afterEach(() => {
    expect(rejected).toEqual([]);
  });

  test("start a run, follow its progress and read its results", async ({
    page,
  }) => {
    const state: State = { status: "queued", done: 0, started: false };
    await mockApi(page, state);

    await page.goto("/evaluations/runs");
    await page.getByRole("button", { name: "Start run" }).click();
    const dialog = page.getByRole("dialog");
    await dialog
      .getByRole("combobox", { name: /^Dataset(?! version)/ })
      .selectOption(SET_ID);
    await dialog.getByRole("button", { name: "Start", exact: true }).click();

    await expect(page).toHaveURL(new RegExp(`/evaluations/runs/${RUN_ID}$`));
    await expect(page.getByText("Items: 1/4 (25%)")).toBeVisible();
    state.status = "completed";
    state.done = 4;
    await expect(page.getByText("Items: 4/4 (100%)")).toBeVisible({
      timeout: 40_000,
    });
    await page.getByRole("button", { name: "How many days of leave?" }).click();
    await expect(
      page.getByRole("region", { name: "Item details" }),
    ).toContainText("Twenty days.");
  });

  test("cancel a running run", async ({ page }) => {
    const state: State = { status: "running", done: 2, started: true };
    await mockApi(page, state);

    await page.goto(`/evaluations/runs/${RUN_ID}`);
    await page.getByRole("button", { name: "Cancel run" }).click();

    await expect(page.getByRole("button", { name: "Run again" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Cancel run" })).toHaveCount(
      0,
    );
  });

  test("compare against the pinned reference run", async ({ page }) => {
    const state: State = { status: "completed", done: 4, started: true };
    await mockApi(page, state);

    await page.goto(`/evaluations/runs/${RUN_ID}`);
    await page.getByRole("link", { name: "Compare" }).click();

    await expect(page.getByText("Regression", { exact: true })).toBeVisible();
    await expect(page.getByRole("cell", { name: "Ten days." })).toBeVisible();
    const filtered = page.waitForRequest((request) =>
      request.url().includes("change=regressed"),
    );
    await page.getByLabel("Kind of change").selectOption("regressed");
    await filtered;
  });
});
