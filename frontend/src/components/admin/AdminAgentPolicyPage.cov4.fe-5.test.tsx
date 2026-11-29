import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminAgentPolicyPage } from "@/components/admin/AdminAgentPolicyPage";

const api = vi.hoisted(() => ({ upsertToolPolicy: vi.fn() }));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "owner" } },
  }),
}));
vi.mock("@/lib/api/admin-agent-policy", () => ({
  getAgentPolicy: async () => ({
    organization_id: "org-1",
    org_budget: {
      max_steps: 10,
      max_tool_calls_per_run: 50,
      max_total_tokens: null,
      max_total_cost_usd: null,
    },
    tool_overrides: [],
    resolved_tools: [],
    policy_updated_at: null,
  }),
  upsertToolPolicy: (name: string, payload: unknown) =>
    api.upsertToolPolicy(name, payload),
  deleteToolPolicy: vi.fn(),
}));
// The table's contract allows a partial draft; send an empty one.
vi.mock("@/components/admin/agent-policy/ToolPolicyTable", () => ({
  ToolPolicyTable: ({
    onSave,
  }: {
    onSave: (toolName: string, draft: object) => void;
  }) => (
    <button type="button" onClick={() => onSave("create.note", {})}>
      save-empty-draft
    </button>
  ),
}));

describe("AdminAgentPolicyPage partial draft", () => {
  it("keeps the tool enabled and inherits every other setting", async () => {
    api.upsertToolPolicy.mockResolvedValue({});
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminAgentPolicyPage />
      </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByText("save-empty-draft"));

    await waitFor(() =>
      expect(api.upsertToolPolicy).toHaveBeenCalledWith("create.note", {
        enabled: true,
        approval_required: null,
        required_roles: null,
        max_calls_per_run: null,
        max_input_bytes: null,
        max_output_bytes: null,
        timeout_ms: null,
        max_retry_attempts: null,
      }),
    );
  });
});
