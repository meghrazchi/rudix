import { expect, test, type Page, type Route } from "@playwright/test";

import { mockCorsHeaders } from "./support/mock-cors";

const SESSION_STORAGE_KEY = "rudix.session.v1";
const ORG_ID = "c8ae2f17-c58e-499e-88bf-e6b0a8648c21";
const RUN_ID = "run-e2e-progress-001";
const APPROVAL_ID = "appr-e2e-progress-001";
const USER_ID = "e2e-user-progress";

const session = {
  userId: USER_ID,
  email: "admin@example.com",
  role: "admin" as const,
  organizationId: ORG_ID,
  organizationName: "Rudix E2E Org",
  accessToken: "e2e-access-token",
  refreshToken: "e2e-refresh-token",
};

const runListItem = {
  run_id: RUN_ID,
  status: "waiting_approval",
  objective: "Compare the two contracts",
  total_cost_usd: "0.0042",
  trace_request_id: null,
  error_message: null,
  started_at: "2026-12-03T08:00:00Z",
  completed_at: null,
  cancelled_at: null,
  created_at: "2026-12-03T08:00:00Z",
  updated_at: "2026-12-03T08:01:00Z",
};

const usage = {
  entries: [
    {
      kind: "model",
      sequence: 1,
      name: "model",
      input_tokens: 900,
      output_tokens: 60,
      cached_tokens: 400,
      total_tokens: 960,
      cost_usd: "0.0030",
      outcome: "success",
      cache_hit: false,
    },
    {
      kind: "tool",
      sequence: 1,
      name: "search_documents",
      total_tokens: 0,
      cost_usd: "0",
      outcome: "success",
      cache_hit: true,
    },
    {
      kind: "tool",
      sequence: 2,
      name: "compare_documents",
      total_tokens: 0,
      cost_usd: "0",
      outcome: "approval_required",
      cache_hit: false,
    },
  ],
  totals: {
    input_tokens: 900,
    output_tokens: 60,
    cached_tokens: 400,
    total_tokens: 960,
    cost_usd: "0.0030",
    model_calls: 1,
    tool_steps: 1,
    cache_hits: 1,
  },
  truncated: false,
};

function approval(status: string) {
  return {
    approval_id: APPROVAL_ID,
    agent_run_id: RUN_ID,
    status,
    request_summary: "Run a restricted tool",
    request_payload: { tool_name: "compare_documents" },
    decision_payload: {},
    created_at: "2026-12-03T08:01:00Z",
    updated_at: "2026-12-03T08:01:00Z",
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

async function seedSession(page: Page) {
  await page.addInitScript(
    ({ key, value }: { key: string; value: string }) => {
      window.localStorage.setItem(key, value);
    },
    { key: SESSION_STORAGE_KEY, value: JSON.stringify(session) },
  );
}

test.describe("Agent run progress — E2E", () => {
  test("a run paused for approval shows its steps, resumes after approval", async ({
    page,
  }) => {
    await seedSession(page);
    let decided = false;
    await page.route("**/api/v1/**", async (route) => {
      const req = route.request();
      const path = new URL(req.url()).pathname.replace(/^\/api\/v1/, "");
      if (req.method() === "OPTIONS") {
        await route.fulfill({ status: 200, headers: mockCorsHeaders(req) });
        return;
      }
      if (path === "/agent/runs") {
        await fulfillJson(route, {
          runs: [
            {
              ...runListItem,
              status: decided ? "completed" : "waiting_approval",
            },
          ],
          total: 1,
          limit: 20,
          offset: 0,
        });
        return;
      }
      if (path === `/agent/runs/${RUN_ID}`) {
        await fulfillJson(route, {
          ...runListItem,
          status: decided ? "completed" : "waiting_approval",
          organization_id: ORG_ID,
          user_id: USER_ID,
          surface: "api",
          budget: { max_total_tokens: 200000, max_total_cost_usd: "1.00" },
          costs: { total_tokens: 960 },
          outcome: decided
            ? { answer: "The contracts differ.", citations: [] }
            : {},
          observations: {},
          error_details: {},
          usage,
          steps: [],
          tool_calls: [],
          approvals: [approval(decided ? "approved" : "pending")],
        });
        return;
      }
      if (path === "/agent/approvals") {
        await fulfillJson(route, {
          approvals: [],
          total: 0,
          limit: 20,
          offset: 0,
        });
        return;
      }
      if (path === `/agent/runs/${RUN_ID}/approvals/${APPROVAL_ID}/decision`) {
        decided = true;
        await fulfillJson(route, approval("approved"));
        return;
      }
      await fulfillJson(route, { detail: "not mocked" }, 404);
    });

    await page.goto("/workspace/agent");
    const progress = page.getByTestId("agent-run-progress");
    await expect(page.getByTestId("agent-progress-approval")).toBeVisible();
    await expect(progress.getByText("Searched the documents")).toBeVisible();
    await expect(progress.getByText("Cached result")).toBeVisible();
    await expect(progress.getByText("960 of 200,000")).toBeVisible();

    await page.getByRole("button", { name: "Approve" }).first().click();

    await expect(page.getByTestId("agent-progress-approval")).toHaveCount(0);
    await expect(page.getByText("The contracts differ.")).toBeVisible();
  });
});
