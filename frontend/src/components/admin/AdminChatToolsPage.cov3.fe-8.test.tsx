import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminChatToolsPage } from "@/components/admin/AdminChatToolsPage";

const fetchTools = vi.hoisted(() => vi.fn());

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "unauthenticated", session: null },
  }),
}));
vi.mock("@/lib/api/admin-chat-tools", () => ({
  getChatToolsAvailability: fetchTools,
}));

describe("AdminChatToolsPage without a session", () => {
  it("is forbidden and does not request tool availability", () => {
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <AdminChatToolsPage />
      </QueryClientProvider>,
    );
    expect(screen.getByText("Forbidden")).toBeInTheDocument();
    expect(fetchTools).not.toHaveBeenCalled();
  });
});
