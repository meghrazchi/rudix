import {
  afterAll,
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
} from "vitest";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { SharedSessionPage } from "@/components/chat/SharedSessionPage";
import { renderWithProviders } from "@/test/render";
import { mockDocumentDetail } from "@/test/msw/fixtures";

const apiBaseUrl = "http://api.test";

const server = setupServer(
  http.get(`${apiBaseUrl}/chat/shared/:token`, () =>
    HttpResponse.json({
      session_id: "session-1",
      title: "Leave",
      shared_at: "2026-06-23T10:00:00Z",
      expires_at: null,
      messages: [
        {
          message_id: "q-1",
          role: "user",
          content: "What is the policy?",
          citations: [],
          created_at: "2026-06-23T10:00:00Z",
        },
        {
          message_id: "a-1",
          role: "assistant",
          content:
            "- **20 days** of leave [1]\n- See <img src=x onerror=alert(1)> [9]",
          citations: [
            {
              document_id: "doc-1",
              chunk_id: "chunk-1",
              filename: "Employee-Handbook.pdf",
              page_number: 3,
              text_snippet: "Employees receive 20 days of annual leave.",
            },
          ],
          created_at: "2026-06-23T10:00:01Z",
        },
      ],
    }),
  ),
  http.get(`${apiBaseUrl}/documents/:id`, () =>
    HttpResponse.json(mockDocumentDetail),
  ),
);

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

beforeEach(() => {
  process.env.NEXT_PUBLIC_API_URL = apiBaseUrl;
});

describe("SharedSessionPage rich answers (R05-12)", () => {
  it("renders Markdown turns with chips for valid markers only", async () => {
    const { container } = renderWithProviders(
      <SharedSessionPage token="share-token" />,
    );

    const chip = await screen.findByRole("button", {
      name: "Source 1: Employee-Handbook.pdf",
    });
    expect(container.querySelectorAll("li li, ul li").length).toBeGreaterThan(
      0,
    );
    expect(container.querySelector("strong")).toHaveTextContent("20 days");
    expect(
      container.querySelectorAll('img:not([src="/brand/rudix-mark.svg"])'),
    ).toHaveLength(0);
    // [9] has no citation behind it and stays text.
    expect(container.textContent).toContain("[9]");

    await userEvent.click(chip);
    expect(
      await screen.findByRole("dialog", { name: /citation preview/i }),
    ).toBeInTheDocument();
  });
});
