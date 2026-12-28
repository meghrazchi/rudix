/**
 * The numbers of the sentence sources: they come with the final text, stand in
 * the same place in the finished and in the reopened answer, and are never raw.
 *
 * Runs in the `chromium-chat-ws` project. No backend runs; all content is
 * synthetic.
 */
import { expect, test, type Page, type Route } from "@playwright/test";

const ORG_ID = "c8ae2f17-c58e-499e-88bf-e6b0a8648c21";
const SESSION_ID = "session-sources";
const CREATED_AT = "2026-06-04T00:00:00Z";

const LEAD = "🌴 You can take 25 days off every year.";
const NOTE = "Plan early, summer fills up quickly.";
const ITEM_ONE = "Up to **five** unused days move on.";
const ITEM_TWO = "Sick days need a note after day three.";
const PERSIAN = "درخواست مرخصی باید دو هفته زودتر ثبت شود.";
const ANSWER = `${LEAD} ${NOTE}\n\n- ${ITEM_ONE}\n- ${ITEM_TWO}\n\n${PERSIAN}`;

const range = (part: string, ...citation_numbers: number[]) => {
  const start = ANSWER.indexOf(part);
  return { start, end: start + part.length, citation_numbers };
};
const sentence_sources = [
  range(LEAD, 1),
  range(ITEM_ONE, 2),
  range(ITEM_TWO, 1, 2),
  range(PERSIAN, 1),
];

const citations = [
  ["Leave-Policy.pdf", 2, "Every employee has 25 days of annual leave."],
  ["Handbook.docx", null, "Up to five days can be carried over."],
].map(([filename, page_number, text_snippet], index) => ({
  document_id: `doc-${index + 1}`,
  chunk_id: `chunk-${index + 1}`,
  filename,
  page_number,
  text_snippet,
  score: 0.9,
}));

const answerFields = {
  confidence_score: 0.9,
  confidence_category: "high",
  not_found: false,
  citation_validation_failed: false,
  citations,
  sentence_sources,
};

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "*",
  "access-control-allow-methods": "GET,POST,PUT,PATCH,DELETE,OPTIONS",
};

const fulfillJson = (route: Route, body: unknown) =>
  route.fulfill({
    status: 200,
    headers: { "content-type": "application/json", ...CORS },
    body: JSON.stringify(body),
  });

const listOf = (items: unknown[]) => ({
  items,
  total: items.length,
  limit: 100,
  offset: 0,
  next_cursor: null,
});

async function openChat(page: Page, stored: unknown[]): Promise<void> {
  const session = {
    session_id: SESSION_ID,
    title: "Leave",
    message_count: stored.length,
    created_at: CREATED_AT,
    updated_at: CREATED_AT,
  };
  const file = {
    document_id: "doc-1",
    filename: "Leave-Policy.pdf",
    file_type: "pdf",
    status: "indexed",
    page_count: 3,
    chunk_count: 9,
    error_message: null,
    error_details: null,
    created_at: CREATED_AT,
    updated_at: CREATED_AT,
  };
  const replies: Record<string, unknown> = {
    "GET /documents": listOf([file]),
    "GET /collections": listOf([]),
    "GET /chat/sessions": listOf(stored.length > 0 ? [session] : []),
    "POST /chat/sessions": session,
    "POST /chat/ws-ticket": { ticket: "ticket", expires_in: 30 },
    // The server sends the newest message first.
    [`GET /chat/sessions/${SESSION_ID}/messages`]: listOf(
      [...stored].reverse(),
    ),
  };
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    if (request.method() === "OPTIONS") {
      await route.fulfill({ status: 200, headers: CORS });
      return;
    }
    const path = new URL(request.url()).pathname.replace(/^\/api\/v1/, "");
    const reply = replies[`${request.method()} ${path}`];
    if (reply === undefined) await route.fallback();
    else await fulfillJson(route, reply);
  });
  await page.addInitScript(
    (value) =>
      window.localStorage.setItem("rudix.session.v1", JSON.stringify(value)),
    {
      userId: "e2e-user-sources",
      email: "member@example.com",
      role: "member",
      organizationId: ORG_ID,
      organizationName: "Rudix E2E Org",
      accessToken: "e2e-access-token-sources",
      refreshToken: "e2e-refresh-token-sources",
    },
  );
  await page.goto(
    stored.length > 0 ? `/chat?session_id=${SESSION_ID}` : "/chat",
  );
}

/** The answer as a reader sees it; the space before a number does not break. */
const EXPECTED =
  /25 days off every year\.\s1\sPlan early, summer fills up quickly\.\s*Up to five unused days move on\.\s2\s*Sick days need a note after day three\.\s12\s*درخواست مرخصی باید دو هفته زودتر ثبت شود\.\s1/;

test.describe("Sentence sources in the chat", () => {
  test("arrive with the final text and stay where they are", async ({
    page,
  }) => {
    let finish: () => void = () => undefined;
    const finished = new Promise<void>((resolve) => {
      finish = resolve;
    });
    let sequence = 0;
    await page.routeWebSocket(/\/chat\/ws/, (ws) => {
      const send = (event: string, payload: unknown) => {
        sequence += 1;
        ws.send(
          JSON.stringify({
            event,
            request_id: "req",
            conversation_id: SESSION_ID,
            message_id: "answer-1",
            sequence,
            stream_sequence: sequence,
            timestamp: CREATED_AT,
            payload,
            safe_error_code: null,
          }),
        );
      };
      ws.onMessage(async (raw) => {
        if (JSON.parse(String(raw)).command !== "chat.start") return;
        send("generation.started", { mode: "live" });
        send("generation.delta", { text: ANSWER.slice(0, 60) });
        send("generation.delta", { text: ANSWER.slice(60) });
        send("generation.final", { answer: ANSWER, ...answerFields });
        await finished;
        send("chat.completed", {
          response: {
            chat_session_id: SESSION_ID,
            message_id: "answer-1",
            answer: ANSWER,
            confidence_explanation: null,
            debug: null,
            created_at: CREATED_AT,
            ...answerFields,
          },
        });
      });
    });
    await openChat(page, []);
    await page
      .getByPlaceholder(/Ask about your documents/i)
      .fill("How many days of leave do I get?");
    await page.getByRole("button", { name: /Send message/i }).click();

    const streaming = page.getByTestId("streaming-answer");
    await expect(streaming).toHaveText(EXPECTED);
    const height = (await streaming.boundingBox())!.height;

    finish();
    await expect(streaming).toHaveCount(0);
    const answer = page.locator('li[data-chat-turn] [data-rich-answer="true"]');
    await expect(answer).toHaveText(EXPECTED);
    expect((await answer.boundingBox())!.height).toBe(height);
  });

  test("are in the reopened answer and lead to the source", async ({
    page,
  }) => {
    await openChat(page, [
      {
        message_id: "q1",
        role: "user",
        content: "How many days of leave do I get?",
        citations: [],
        created_at: CREATED_AT,
      },
      {
        message_id: "a1",
        role: "assistant",
        content: ANSWER,
        created_at: "2026-06-04T00:00:01Z",
        ...answerFields,
      },
    ]);
    const turn = page.locator('li[data-chat-turn="a1"]');
    const answer = turn.locator('[data-rich-answer="true"]');
    await expect(answer).toHaveText(EXPECTED);
    await answer
      .getByRole("button", { name: "Source 2: Handbook.docx" })
      .first()
      .click();
    await expect(
      page
        .getByRole("complementary")
        .getByRole("heading", { name: "Handbook.docx", level: 2 }),
    ).toBeVisible();
  });
});
