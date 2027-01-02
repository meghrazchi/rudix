import { expect, test, type Page, type Route } from "@playwright/test";

import { mockCorsHeaders } from "./support/mock-cors";

const NOW = "2027-01-02T08:00:00Z";
const RUN_ID = "run-e2e-workflow";
const TASK = "Compare our remote work policies";

const session = {
  userId: "e2e-user-workflow",
  email: "admin@example.com",
  role: "admin" as const,
  organizationId: "c8ae2f17-c58e-499e-88bf-e6b0a8648c21",
  organizationName: "Rudix E2E Org",
  accessToken: "e2e-access-token",
  refreshToken: "e2e-refresh-token",
};

const STEPS = [
  "read_documents",
  "draft_sections",
  "check_sources",
  "build_report",
];

const report = {
  workflow_type: "policy_comparison",
  sections: [
    {
      key: "differences",
      title: "Differences",
      body: "- The 2025 policy allows three days.",
      not_found: false,
      sources: [1],
      sentence_sources: [{ start: 2, end: 36, citation_numbers: [1] }],
      confidence: {},
    },
  ],
  documents: [{ document_id: "d-2", filename: "policy-2025.pdf", passages: 1 }],
  left_out: 0,
  removed: 1,
};

function run(status: string, finished: number) {
  return {
    run_id: RUN_ID,
    organization_id: session.organizationId,
    user_id: session.userId,
    status,
    surface: "api",
    objective: TASK,
    workflow_type: "policy_comparison",
    can_retry: status === "failed",
    error_message: status === "failed" ? "The service is not available." : null,
    error_details: {},
    outcome:
      status === "completed"
        ? {
            answer: "<redacted:answer>",
            citations: [
              {
                document_id: "d-2",
                chunk_id: "c-2",
                filename: "policy-2025.pdf",
                page_number: 1,
              },
            ],
            report,
          }
        : {},
    steps: STEPS.slice(0, finished + 1).map((step_name, index) => ({
      step_id: `s-${index}`,
      sequence: index + 1,
      step_name,
      status: index < finished ? "completed" : "failed",
      inputs: {},
      outputs: {},
      created_at: NOW,
      updated_at: NOW,
    })),
    tool_calls: [],
    approvals: [],
    created_at: NOW,
    updated_at: NOW,
  };
}

async function reply(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    status,
    headers: {
      "content-type": "application/json",
      ...mockCorsHeaders(route.request()),
    },
    body: JSON.stringify(body),
  });
}

async function mockApi(page: Page) {
  const state = { retried: false, started: null as unknown };
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^\/api\/v1/, "");
    if (request.method() === "OPTIONS") {
      await route.fulfill({ status: 200, headers: mockCorsHeaders(request) });
    } else if (path === "/agent/workflows/documents") {
      await reply(route, {
        documents: [
          ["d-1", "policy-2024.pdf", true],
          ["d-2", "policy-2025.pdf", true],
          ["d-3", "lunch-menu.pdf", false],
        ].map(([document_id, filename, suggested]) => ({
          document_id,
          filename,
          suggested,
        })),
      });
    } else if (path === `/agent/runs/${RUN_ID}/retry`) {
      state.retried = true;
      await reply(route, { run: { run_id: RUN_ID, status: "queued" } });
    } else if (path === `/agent/runs/${RUN_ID}`) {
      await reply(
        route,
        state.retried ? run("completed", 4) : run("failed", 1),
      );
    } else if (path === "/agent/runs" && request.method() === "POST") {
      state.started = request.postDataJSON();
      await reply(route, { run: { run_id: RUN_ID, status: "queued" } });
    } else if (path === "/agent/runs") {
      await reply(route, { runs: [], total: 0, limit: 20, offset: 0 });
    } else if (path === "/agent/approvals") {
      await reply(route, { items: [], total: 0 });
    } else {
      await reply(route, {}, 404);
    }
  });
  return state;
}

test("a task goes from the form over a retry to a report with sources", async ({
  page,
}) => {
  await page.addInitScript((value) => {
    window.localStorage.setItem("rudix.session.v1", value);
  }, JSON.stringify(session));
  const state = await mockApi(page);

  await page.goto("/workspace/agent");
  await page.getByLabel("What should be done?").fill(TASK);
  await page.getByRole("button", { name: "Find documents" }).click();
  await expect(page.getByLabel("policy-2024.pdf")).toBeChecked();
  await expect(page.getByLabel("lunch-menu.pdf")).not.toBeChecked();
  await page.getByRole("button", { name: "Start the task" }).click();

  const progress = page.getByRole("list", { name: "Progress" });
  await expect(progress.getByRole("listitem")).toHaveText([
    "Read documents, done",
    "Write the report, failed",
    "Check the sources, not started",
    "Put the report together, not started",
  ]);
  expect(state.started).toMatchObject({
    request: {
      workflow_type: "policy_comparison",
      document_ids: ["d-1", "d-2"],
    },
  });

  await page
    .getByRole("main")
    .getByRole("button", { name: "Try again" })
    .click();
  const result = page.getByRole("region", { name: "Report" });
  await expect(
    result.getByText("The 2025 policy allows three days."),
  ).toBeVisible();
  await expect(
    result.getByText("1 statement without a source was left out."),
  ).toBeVisible();
  await result.locator('[data-citation-chip="1"]').click();
  await expect(page.getByRole("dialog")).toBeVisible();
});
