// @vitest-environment node
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToString } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { AnswerShareModal } from "@/components/chat/AnswerShareModal";

vi.mock("@/lib/api/answer-shares", () => ({
  createAnswerShare: vi.fn(),
  listAnswerShares: vi.fn(),
  revokeAnswerShare: vi.fn(),
}));

describe("AnswerShareModal server render", () => {
  it("lists a cached share without inventing a link origin", () => {
    const queryClient = new QueryClient();
    queryClient.setQueryData(["chat", "answer-shares", "message-1"], {
      items: [
        {
          share_id: "share-1",
          token: "secret-token",
          access_mode: "org_only",
          has_password: false,
          expires_at: null,
        },
      ],
    });

    const html = renderToString(
      <QueryClientProvider client={queryClient}>
        <AnswerShareModal messageId="message-1" onClose={vi.fn()} />
      </QueryClientProvider>,
    );

    expect(html).toContain("Active links");
    expect(html).toContain("Expires: Never");
    expect(html).not.toContain("secret-token");
    expect(html).not.toContain("/chat/answer-shared/");
  });
});
