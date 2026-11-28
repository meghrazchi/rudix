/**
 * R05-12: rich answers stream without layout shift and render safely.
 *
 * Runs in the `chromium-chat-ws` project (WebSocket chat, rich answers on).
 * The answer streams over page.routeWebSocket in timed deltas; a
 * PerformanceObserver records every layout shift with its sources, and the
 * test fails if any source lies inside a closed block. The finished answer
 * carries a small XSS corpus and citation markers: every marker must become
 * a chip and nothing unsafe may reach the DOM. No backend runs.
 */
import {
  expect,
  test,
  type Page,
  type Route,
  type WebSocketRoute,
} from "@playwright/test";

import { dismissOnboardingChecklist } from "./support/onboarding";

const SESSION_STORAGE_KEY = "rudix.session.v1";
const ORG_ID = "c8ae2f17-c58e-499e-88bf-e6b0a8648c21";
const SESSION_ID = "session-rich";
const MESSAGE_ID = "5b1c3a52-8f0e-4d6b-9a77-0e4f2c1d9b10";

const DELTAS = [
  "### Leave policy\n\nEmployees get **25 days** of annual leave.",
  "\n\n- Carry-over is capped at five days\n- Requests go through the portal",
  "\n\nExample request:\n\n```\nPOST /leave",
  "\n{ days: 3 }\n```\n\nApproval takes two working days.",
];

const FINAL_ANSWER = [
  "### Leave policy",
  "Employees get **25 days** of annual leave [1]. Carry-over is capped [2].",
  "- Requests go through [the portal](https://hr.example.com/leave) [1, 2]",
  '<img src=x onerror="window.__xss=1"> <script>window.__xss=2</script>',
  "[Open](javascript:window.__xss=3) and ![tracker](https://evil.example/p.png)",
  "`[1]` in code stays text.",
].join("\n\n");

const memberSession = {
  userId: "e2e-user-rich",
  email: "member@example.com",
  role: "member" as const,
  organizationId: ORG_ID,
  organizationName: "Rudix E2E Org",
  accessToken: "e2e-access-token-rich",
  refreshToken: "e2e-refresh-token-rich",
};

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "*",
  "access-control-allow-methods": "GET,POST,PUT,PATCH,DELETE,OPTIONS",
};

const citations = [
  {
    document_id: "doc-rich-1",
    chunk_id: "chunk-rich-1",
    filename: "Leave-Policy.pdf",
    page_number: 2,
    text_snippet: "Employees get 25 days of annual leave.",
    score: 0.9,
  },
  {
    document_id: "doc-rich-2",
    chunk_id: "chunk-rich-2",
    filename: "Handbook.docx",
    page_number: 7,
    text_snippet: "Carry-over is capped at five days.",
    score: 0.8,
  },
];

async function fulfillJson(route: Route, body: unknown): Promise<void> {
  await route.fulfill({
    status: 200,
    headers: { "content-type": "application/json", ...CORS },
    body: JSON.stringify(body),
  });
}

async function installApiMocks(page: Page): Promise<void> {
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^\/api\/v1/, "");
    const method = request.method();
    if (method === "OPTIONS") {
      await route.fulfill({ status: 200, headers: CORS });
      return;
    }
    if (path === "/documents" && method === "GET") {
      await fulfillJson(route, {
        items: [
          {
            document_id: "doc-rich-1",
            filename: "Leave-Policy.pdf",
            file_type: "pdf",
            status: "indexed",
            page_count: 3,
            chunk_count: 9,
            error_message: null,
            error_details: null,
            created_at: "2026-06-04T00:00:00Z",
            updated_at: "2026-06-04T00:00:00Z",
          },
        ],
        total: 1,
        limit: 20,
        offset: 0,
      });
      return;
    }
    if (
      (path === "/collections" || path === "/chat/sessions") &&
      method === "GET"
    ) {
      await fulfillJson(route, { items: [], total: 0, limit: 20, offset: 0 });
      return;
    }
    if (path === "/chat/sessions" && method === "POST") {
      await fulfillJson(route, {
        session_id: SESSION_ID,
        title: "Leave",
        message_count: 0,
        created_at: "2026-06-04T00:00:00Z",
        updated_at: "2026-06-04T00:00:00Z",
      });
      return;
    }
    if (path === `/chat/sessions/${SESSION_ID}/messages` && method === "GET") {
      await fulfillJson(route, {
        items: [],
        total: null,
        limit: 100,
        offset: 0,
        next_cursor: null,
      });
      return;
    }
    if (path === "/chat/ws-ticket" && method === "POST") {
      await fulfillJson(route, { ticket: "ticket-rich", expires_in: 30 });
      return;
    }
    await route.fallback();
  });
}

let sequence = 0;

function event(
  name: string,
  extra: {
    stream_sequence?: number;
    payload?: Record<string, unknown> | null;
    message_id?: string | null;
  } = {},
): string {
  sequence += 1;
  return JSON.stringify({
    event: name,
    request_id: "req-rich",
    conversation_id: SESSION_ID,
    message_id: extra.message_id === undefined ? MESSAGE_ID : extra.message_id,
    sequence,
    stream_sequence: extra.stream_sequence ?? null,
    timestamp: new Date().toISOString(),
    payload: extra.payload ?? null,
    safe_error_code: null,
  });
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

type ShiftRecord = { value: number; closedSources: number; sources: string[] };

declare global {
  interface Window {
    __shifts?: ShiftRecord[];
    __xss?: number;
  }
}

test.describe("Rich answers (R05-12)", () => {
  test("streams without shifting closed blocks and renders the final answer safely", async ({
    page,
  }) => {
    // Record layout shifts before any app code runs.
    await page.addInitScript(() => {
      window.__shifts = [];
      type Attribution = { node?: Node | null };
      type ShiftEntry = PerformanceEntry & {
        value: number;
        sources?: Attribution[];
      };
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries() as ShiftEntry[]) {
          const nodes = (entry.sources ?? [])
            .map((source) => source.node)
            .filter((node): node is Node => Boolean(node));
          const inClosed = nodes.filter((node) => {
            const element = node instanceof Element ? node : node.parentElement;
            return Boolean(element?.closest('[data-answer-block="closed"]'));
          });
          window.__shifts?.push({
            value: entry.value,
            closedSources: inClosed.length,
            sources: nodes.map((node) =>
              node instanceof Element ? node.tagName : node.nodeName,
            ),
          });
        }
      }).observe({ type: "layout-shift", buffered: true });
    });

    let socket: WebSocketRoute | null = null;
    let streamDone: () => void = () => undefined;
    const streamed = new Promise<void>((resolve) => {
      streamDone = resolve;
    });
    let releaseFinal: () => void = () => undefined;
    const finalReleased = new Promise<void>((resolve) => {
      releaseFinal = resolve;
    });

    await page.routeWebSocket(/\/chat\/ws/, (ws) => {
      socket = ws;
      ws.onMessage(async (raw) => {
        const command = JSON.parse(String(raw)) as { command: string };
        if (command.command !== "chat.start") return;
        ws.send(event("chat.request.received", { message_id: null }));
        ws.send(
          event("generation.started", {
            stream_sequence: 1,
            payload: { mode: "live" },
          }),
        );
        // Wait past the 500 ms input window so shifts are not excluded as
        // input-driven, then stream one delta every 350 ms.
        await sleep(700);
        for (const [index, text] of DELTAS.entries()) {
          ws.send(
            event("generation.delta", {
              stream_sequence: index + 2,
              payload: { text },
            }),
          );
          await sleep(350);
        }
        streamDone();
        await finalReleased;
        const response = {
          chat_session_id: SESSION_ID,
          message_id: MESSAGE_ID,
          answer: FINAL_ANSWER,
          confidence_score: 0.82,
          confidence_category: "high",
          confidence_explanation: null,
          not_found: false,
          citations,
          citation_validation_failed: false,
          debug: null,
          created_at: "2026-06-04T00:00:05Z",
        };
        ws.send(
          event("generation.final", {
            stream_sequence: 20,
            payload: {
              answer: FINAL_ANSWER,
              not_found: false,
              citations,
              confidence_score: 0.82,
              confidence_category: "high",
              citation_validation_failed: false,
            },
          }),
        );
        ws.send(
          event("chat.completed", {
            stream_sequence: 21,
            payload: { response },
          }),
        );
      });
    });

    await installApiMocks(page);
    await page.goto("/chat");
    await page.evaluate(
      ({ key, value }) =>
        window.localStorage.setItem(key, JSON.stringify(value)),
      { key: SESSION_STORAGE_KEY, value: memberSession },
    );
    await page.goto("/chat");
    await dismissOnboardingChecklist(page);

    await page
      .getByPlaceholder(/Type a message/i)
      .fill("How many days of annual leave do employees get?");
    await page.getByRole("button", { name: /Send message/i }).click();

    const streaming = page.getByTestId("streaming-answer");
    await expect(streaming).toHaveAttribute("data-rich-answer", "true");
    await expect(streaming.locator("h3")).toHaveText("Leave policy");

    // Tag the first closed block's node; it must be the same node later.
    await expect(
      streaming.locator('[data-answer-block="closed"]').first(),
    ).toBeVisible();
    await streaming
      .locator('[data-answer-block="closed"] h3')
      .evaluate((node) => {
        (node as HTMLElement & { __kept?: boolean }).__kept = true;
      });

    await streamed;
    await expect(streaming).toContainText("Approval takes two working days.");
    // The unclosed fence rendered as plain pre while it streamed, and the
    // closed fence is a code block now.
    await expect(streaming.locator("pre")).toContainText("POST /leave");
    expect(
      await streaming
        .locator('[data-answer-block="closed"] h3')
        .evaluate(
          (node) =>
            (node as HTMLElement & { __kept?: boolean }).__kept === true,
        ),
    ).toBe(true);

    // Let the last frames settle, then read the shift record.
    await page.waitForTimeout(300);
    const shifts = await page.evaluate(() => window.__shifts ?? []);
    const closedShifts = shifts.filter((shift) => shift.closedSources > 0);
    test.info().annotations.push({
      type: "layout-shift",
      description: JSON.stringify({
        entries: shifts.length,
        total: shifts.reduce((sum, shift) => sum + shift.value, 0),
        closedBlockEntries: closedShifts.length,
      }),
    });
    expect(closedShifts).toEqual([]);

    releaseFinal();
    await expect(page.getByTestId("streaming-answer")).toHaveCount(0);
    const turn = page.locator("li[data-chat-turn]");
    await expect(turn).toHaveCount(1);

    // Every marker is a chip: [1], [2], then [1, 2] (two chips); not in code.
    await expect(
      turn.getByRole("button", { name: "Source 1: Leave-Policy.pdf" }),
    ).toHaveCount(2);
    await expect(
      turn.getByRole("button", { name: "Source 2: Handbook.docx" }),
    ).toHaveCount(2);
    await expect(turn.locator("code")).toContainText("[1]");

    // Nothing unsafe reached the DOM or ran.
    const answer = turn.locator('[data-rich-answer="true"]');
    await expect(answer.locator("img, script, iframe, svg")).toHaveCount(0);
    expect(await page.evaluate(() => window.__xss)).toBeUndefined();
    const hrefs = await answer
      .locator("a")
      .evaluateAll((links) => links.map((a) => a.getAttribute("href")));
    expect(hrefs).toEqual(["https://hr.example.com/leave"]);
    await expect(answer.locator("a")).toHaveAttribute(
      "rel",
      "noopener noreferrer nofollow",
    );
    await expect(answer).toContainText("tracker");
    const handlerAttributes = await answer.evaluate((root) =>
      Array.from(root.querySelectorAll("*")).flatMap((element) =>
        Array.from(element.attributes)
          .map((attribute) => attribute.name)
          .filter((name) => name.startsWith("on")),
      ),
    );
    expect(handlerAttributes).toEqual([]);

    // A chip opens the citation details for that source.
    await turn
      .getByRole("button", { name: "Source 2: Handbook.docx" })
      .first()
      .click();
    await expect(
      page
        .getByRole("complementary")
        .getByRole("heading", { name: "Handbook.docx", level: 3 }),
    ).toBeVisible();
    expect(socket).not.toBeNull();
  });
});
