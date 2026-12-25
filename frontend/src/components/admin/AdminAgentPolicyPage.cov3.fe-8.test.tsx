import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminAgentPolicyPage } from "@/components/admin/AdminAgentPolicyPage";

const api = vi.hoisted(() => ({
  getAgentPolicy: vi.fn(),
  upsertToolPolicy: vi.fn(),
  deleteToolPolicy: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "u-1",
        email: "owner@example.com",
        organizationId: "org-1",
        organizationName: "Org",
        role: "owner",
      },
    },
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));

vi.mock("@/lib/api/admin-agent-policy", () => ({
  getAgentPolicy: () => api.getAgentPolicy(),
  upsertToolPolicy: (name: string, payload: unknown) =>
    api.upsertToolPolicy(name, payload),
  deleteToolPolicy: (name: string) => api.deleteToolPolicy(name),
}));

const tool = {
  tool_name: "create.note",
  enabled: true,
  approval_required: true,
  required_roles: ["owner"],
  max_calls_per_run: 5,
  max_input_bytes: 4096,
  max_output_bytes: 4096,
  timeout_ms: 5000,
  max_retry_attempts: 0,
  is_overridden: true,
};

const policy = {
  organization_id: "org-1",
  org_budget: {
    max_steps: 10,
    max_tool_calls_per_run: 50,
    max_total_tokens: null,
    max_total_cost_usd: null,
  },
  tool_overrides: [{ tool_name: "create.note", enabled: true }],
  resolved_tools: [tool],
  policy_updated_at: null,
};

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AdminAgentPolicyPage />
    </QueryClientProvider>,
  );
}

function removeOverride() {
  fireEvent.click(screen.getByRole("button", { name: "Edit" }));
  fireEvent.click(screen.getByRole("button", { name: "Remove override" }));
}

beforeEach(() => {
  vi.resetAllMocks();
  api.getAgentPolicy.mockResolvedValue(policy);
});

describe("AdminAgentPolicyPage override removal and failures", () => {
  it("removes an override and reloads the policy", async () => {
    api.deleteToolPolicy.mockResolvedValue(undefined);
    renderPage();
    await screen.findByText("create.note");
    removeOverride();
    await waitFor(() =>
      expect(api.deleteToolPolicy).toHaveBeenCalledWith("create.note"),
    );
    await waitFor(() => expect(api.getAgentPolicy).toHaveBeenCalledTimes(2));
    expect(screen.queryByText(/Last updated/)).toBeNull();
  });

  it("reports a failed removal", async () => {
    api.deleteToolPolicy.mockRejectedValue(new Error("Removal refused"));
    renderPage();
    await screen.findByText("create.note");
    removeOverride();
    expect(await screen.findByText("Removal refused")).toBeInTheDocument();
    expect(api.getAgentPolicy).toHaveBeenCalledTimes(1);
  });

  it("shows the forbidden state when the API answers 403", async () => {
    api.getAgentPolicy.mockRejectedValue({ status: 403 });
    renderPage();
    expect(
      await screen.findByRole("link", { name: /back to chat/i }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/budgets/)).toBeNull();
  });

  it("shows the empty state when there is no policy data", async () => {
    api.getAgentPolicy.mockResolvedValue(null);
    renderPage();
    expect(
      await screen.findByText("No agent policy data available."),
    ).toBeInTheDocument();
  });
});
