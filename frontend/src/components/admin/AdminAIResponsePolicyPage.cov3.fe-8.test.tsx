import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AdminAIResponsePolicyPage } from "@/components/admin/AdminAIResponsePolicyPage";

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));
vi.mock("@/lib/api/ai-response-policy", () => ({
  listAiResponsePolicies: vi.fn(async () => ({})),
  getActiveAiResponsePolicy: vi.fn(),
  createAiResponsePolicy: vi.fn(),
  updateAiResponsePolicy: vi.fn(),
  deleteAiResponsePolicy: vi.fn(),
  activateAiResponsePolicy: vi.fn(),
  deactivateAiResponsePolicy: vi.fn(),
  previewAiResponsePolicy: vi.fn(),
  listPolicyEvaluationLogs: vi.fn(async () => ({})),
}));

describe("AdminAIResponsePolicyPage payloads without items", () => {
  it("still renders the policy tab and an empty decision log", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminAIResponsePolicyPage />
      </QueryClientProvider>,
    );
    expect(
      await screen.findByRole("button", { name: "New Policy" }),
    ).toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", { name: "Decision Logs" }),
    );
    expect(
      await screen.findByText("No policy decisions logged"),
    ).toBeInTheDocument();
  });
});
