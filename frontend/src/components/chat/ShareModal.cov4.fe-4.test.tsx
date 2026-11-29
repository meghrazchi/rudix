// @vitest-environment node
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { ShareModal } from "@/components/chat/ShareModal";

describe("ShareModal without a window", () => {
  it("never renders a token-bearing URL during server rendering", () => {
    expect(typeof window).toBe("undefined");
    const client = new QueryClient();
    client.setQueryData(["chat", "shares", "session-1"], {
      items: [
        {
          share_id: "share-1",
          session_id: "session-1",
          token: "secret-token",
          created_at: "2026-06-15T10:00:00Z",
          expires_at: null,
          is_revoked: false,
          shared_by_user_id: "user-1",
        },
      ],
      total: 1,
    });

    const html = renderToStaticMarkup(
      <QueryClientProvider client={client}>
        <ShareModal
          sessionId="session-1"
          sessionTitle="Leave chat"
          onClose={() => {}}
        />
      </QueryClientProvider>,
    );

    expect(html).toContain("Leave chat");
    expect(html).toContain("Active");
    expect(html).not.toContain("secret-token");
    expect(html).not.toContain("/chat/shared/");
  });
});
