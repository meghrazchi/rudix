import {
  onlineManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AdminGovernancePage } from "@/components/admin/AdminGovernancePage";
import { queryKeys } from "@/lib/api/query";

const api = vi.hoisted(() => ({
  getGovernancePolicy: vi.fn(),
  updateGovernancePolicy: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: { userId: "u-1", role: "owner", organizationId: "org-1" },
    },
  }),
}));

vi.mock("@/lib/api/admin-governance", () => ({
  getGovernancePolicy: () => api.getGovernancePolicy(),
  updateGovernancePolicy: (payload: unknown) =>
    api.updateGovernancePolicy(payload),
  DEFAULT_PROVIDER_SECURITY: {
    local_only_mode: false,
    cloud_fallback_allowed: true,
    allowed_provider_profiles: [],
    admin_only_model_selection: true,
    retention_warning_acknowledged: false,
  },
}));

const RESPONSE = {
  organization_id: "org-1",
  policy: {
    agentic_mode_enabled: true,
    mcp_exposure_enabled: false,
    allow_side_effect_tools: false,
    allowed_tool_names: [],
    budgets: {
      max_steps: 12,
      max_tool_calls_per_run: 30,
      max_tool_timeout_ms: 8000,
      max_tool_input_bytes: 32768,
      max_tool_output_bytes: 65536,
      max_tool_retry_attempts: 1,
      max_total_tokens: null,
      max_total_cost_usd: null,
    },
    external_mcp_servers: [],
  },
  tool_catalog: [],
  warnings: [],
};

afterEach(() => {
  onlineManager.setOnline(true);
});

describe("AdminGovernancePage queued save", () => {
  it("does not send a save once the loaded policy has been dropped", async () => {
    api.getGovernancePolicy.mockResolvedValue(RESPONSE);
    const client = new QueryClient({
      defaultOptions: {
        queries: { retry: false },
        mutations: { retry: false },
      },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminGovernancePage />
      </QueryClientProvider>,
    );
    await screen.findByText("Tool allowlist");

    // Offline, the save is queued and runs later against the current state.
    act(() => onlineManager.setOnline(false));
    fireEvent.click(
      screen.getByRole("button", { name: "Save governance policy" }),
    );
    api.getGovernancePolicy.mockReturnValue(new Promise(() => {}));
    act(() => {
      void client.resetQueries({ queryKey: queryKeys.admin.governance });
    });
    await screen.findByText("Loading governance settings");

    act(() => onlineManager.setOnline(true));

    await waitFor(() =>
      expect(
        (client.getMutationCache().getAll()[0]?.state.error as Error | null)
          ?.message,
      ).toBe("Governance policy is not loaded."),
    );
    expect(api.updateGovernancePolicy).not.toHaveBeenCalled();
  });
});
