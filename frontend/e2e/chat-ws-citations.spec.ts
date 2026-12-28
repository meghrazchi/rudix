/**
 * From a sentence of the answer to the marked passage in its file, and back.
 *
 * Runs in the `chromium-chat-ws` project on a stored conversation. The answers
 * carry no markers, as the backend sends them: the numbers come from the
 * verified statements. No backend runs; all content is synthetic.
 */
import { expect, test, type Page, type Route } from "@playwright/test";

const ORG_ID = "c8ae2f17-c58e-499e-88bf-e6b0a8648c21";
const SESSION_ID = "session-citations";
const FIRST = "Employees get 25 days of leave.";
const SECOND = "Five unused days move to the next year.";
const CREATED_AT = "2026-06-04T00:00:00Z";

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "*",
  "access-control-allow-methods": "GET,POST,PUT,PATCH,DELETE,OPTIONS",
};

const citations = [
  {
    document_id: "doc-1",
    chunk_id: "chunk-1",
    filename: "Leave-Policy.pdf",
    page_number: 2,
    text_snippet: "Every employee has 25 days of annual leave.",
    score: 0.9,
  },
  {
    document_id: "doc-2",
    chunk_id: "chunk-2",
    filename: "Handbook.docx",
    page_number: null,
    text_snippet: "Up to five days can be carried over.",
    score: 0.8,
  },
];

const claim = (index: number, text: string) => ({
  claim_index: index,
  claim_text: text,
  support_status: "supported",
  support_score: 0.9,
  citation_indices: [index],
});

const messages = [
  { message_id: "q1", role: "user", content: "How many days?" },
  {
    message_id: "a1",
    role: "assistant",
    content: `${FIRST} ${SECOND}`,
    confidence_score: 0.9,
    confidence_category: "high",
    citations,
    trust_metadata: {
      citations,
      grounded_verification: {
        applied: true,
        claims: [claim(1, FIRST), claim(2, SECOND)],
      },
    },
  },
  { message_id: "q2", role: "user", content: "May I bring my dog?" },
  {
    message_id: "a2",
    role: "assistant",
    content: "I could not find the answer in the provided documents.",
    confidence_score: 0.1,
    confidence_category: "low",
    trust_metadata: { not_found: true, citations: [] },
  },
].map((message, index) => ({
  citations: [],
  created_at: `2026-06-04T00:00:0${index}Z`,
  ...message,
}));

async function fulfillJson(route: Route, body: unknown): Promise<void> {
  await route.fulfill({
    status: 200,
    headers: { "content-type": "application/json", ...CORS },
    body: JSON.stringify(body),
  });
}

async function openChat(page: Page): Promise<void> {
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^\/api\/v1/, "");
    if (request.method() === "OPTIONS") {
      await route.fulfill({ status: 200, headers: CORS });
      return;
    }
    const passage = path.match(/^\/documents\/([^/]+)\/chunks\/([^/]+)\/pass/);
    if (passage) {
      const cited = citations.find((item) => item.chunk_id === passage[2])!;
      const before = "Before the sentence. ";
      await fulfillJson(route, {
        document_id: cited.document_id,
        chunk_id: cited.chunk_id,
        filename: cited.filename,
        file_type: cited.filename.split(".").pop(),
        page_number: cited.page_number,
        page_count: cited.page_number ? 3 : null,
        section: null,
        text: `${before}${cited.text_snippet} After the sentence.`,
        highlight_start: before.length,
        highlight_end: before.length + cited.text_snippet.length,
        pages: [],
        page_mark: "none",
      });
      return;
    }
    if (path === `/chat/sessions/${SESSION_ID}/messages`) {
      await fulfillJson(route, {
        // The server sends the newest message first.
        items: [...messages].reverse(),
        total: messages.length,
        limit: 100,
        offset: 0,
        next_cursor: null,
      });
      return;
    }
    if (path === "/chat/sessions" && request.method() === "GET") {
      await fulfillJson(route, {
        items: [
          {
            session_id: SESSION_ID,
            title: "Leave",
            message_count: messages.length,
            created_at: CREATED_AT,
            updated_at: CREATED_AT,
          },
        ],
        total: 1,
        limit: 20,
        offset: 0,
      });
      return;
    }
    if (path === "/documents") {
      // Without a searchable file the composer is disabled.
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
      await fulfillJson(route, {
        items: [file],
        total: 1,
        limit: 20,
        offset: 0,
      });
      return;
    }
    if (path === "/collections") {
      await fulfillJson(route, { items: [], total: 0, limit: 20, offset: 0 });
      return;
    }
    await route.fallback();
  });
  await page.addInitScript(
    (session) => {
      window.localStorage.setItem("rudix.session.v1", JSON.stringify(session));
    },
    {
      userId: "e2e-user-citations",
      email: "member@example.com",
      role: "member",
      organizationId: ORG_ID,
      organizationName: "Rudix E2E Org",
      accessToken: "e2e-access-token-citations",
      refreshToken: "e2e-refresh-token-citations",
    },
  );
  await page.goto(`/chat?session_id=${SESSION_ID}`);
}

test.describe("Citations in the chat", () => {
  test("lead from the sentence to the marked passage and back, by keyboard", async ({
    page,
  }) => {
    await openChat(page);
    const turn = page.locator('li[data-chat-turn="a1"]');
    const number = turn.getByRole("button", {
      name: "Source 2: Handbook.docx",
    });
    await expect(number).toBeVisible();

    // The number and its row in the list belong together.
    const row = turn.getByRole("listitem").filter({ hasText: "Handbook.docx" });
    await expect(row).toContainText("Up to five days can be carried over.");
    await number.hover();
    await expect(row.getByRole("button")).toHaveAttribute("data-linked", /.*/);

    await number.focus();
    await page.keyboard.press("Enter");
    const source = page.getByRole("complementary", { name: "Opened source" });
    await expect(
      source.getByRole("heading", { name: "Handbook.docx" }),
    ).toBeFocused();
    await expect(source.locator("mark")).toHaveText(
      "Up to five days can be carried over.",
    );

    await source.getByRole("button", { name: "Previous source" }).click();
    await expect(source.locator("mark")).toHaveText(
      "Every employee has 25 days of annual leave.",
    );
    // Opening the file leads back to this chat, not to an empty one.
    await expect(
      source.getByRole("link", { name: "Open the file" }),
    ).toHaveAttribute("href", /back=%2Fchat%3Fsession_id%3Dsession-citations/);

    await page.keyboard.press("Escape");
    await expect(source).toHaveCount(0);
    await expect(number).toBeFocused();
  });

  test("a question without an answer can be changed at once", async ({
    page,
  }) => {
    await openChat(page);
    const turn = page.locator('li[data-chat-turn="a2"]');
    await expect(
      turn.getByText("Your files do not contain an answer to this question."),
    ).toBeVisible();
    await turn.getByRole("button", { name: "Change the question" }).click();
    const composer = page.getByPlaceholder(/Ask about your documents/);
    await expect(composer).toBeFocused();
    await expect(composer).toHaveValue("May I bring my dog?");
  });
});
