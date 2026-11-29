import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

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
      session: {
        userId: "u-1",
        email: "a@example.com",
        role: "owner",
        organizationId: "org-1",
        organizationName: "Org",
      },
    },
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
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

const BUDGETS = {
  max_steps: 12,
  max_tool_calls_per_run: 30,
  max_tool_timeout_ms: 8000,
  max_tool_input_bytes: 32768,
  max_tool_output_bytes: 65536,
  max_tool_retry_attempts: 1,
  max_total_tokens: 100,
  max_total_cost_usd: 4,
};

function policyResponse() {
  return {
    organization_id: "org-1",
    policy: {
      agentic_mode_enabled: true,
      mcp_exposure_enabled: false,
      allow_side_effect_tools: false,
      allowed_tool_names: [],
      budgets: BUDGETS,
      external_mcp_servers: [],
    },
    mcp_status: {
      feature_enable_mcp: false,
      mcp_transport: "streamable_http",
      mcp_http_path: "/mcp",
      mcp_http_host: "0.0.0.0",
      mcp_http_port: 8010,
      mcp_auth_required: true,
      mcp_rate_limit_enabled: true,
      feature_enable_external_mcp_connectors: false,
      configured_global_external_servers: 0,
    },
    tool_catalog: [],
    warnings: [],
  };
}

function saveResponse(policy: unknown) {
  return {
    organization_id: "org-1",
    policy,
    warnings: ["Saved with warnings"],
    updated_at: "2026-06-01T00:00:00Z",
    updated_by_user_id: "u-1",
  };
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AdminGovernancePage />
    </QueryClientProvider>,
  );
  return client;
}

const save = () =>
  fireEvent.click(
    screen.getByRole("button", { name: "Save governance policy" }),
  );

beforeEach(() => {
  vi.clearAllMocks();
  api.getGovernancePolicy.mockResolvedValue(policyResponse());
  api.updateGovernancePolicy.mockImplementation(async (policy) =>
    saveResponse(policy),
  );
});

describe("AdminGovernancePage remaining paths", () => {
  it("retries a failed load", async () => {
    api.getGovernancePolicy.mockRejectedValueOnce(new Error("boom"));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Tool allowlist")).toBeInTheDocument();
    expect(api.getGovernancePolicy).toHaveBeenCalledTimes(2);
    expect(screen.getByText("MCP feature flag").nextSibling).toHaveTextContent(
      "Disabled",
    );
  });

  it("keeps required budgets on blank input and clears a blank cost", async () => {
    renderPage();
    await screen.findByText("Budgets");
    for (const label of [
      "Max steps",
      "Max tool timeout (ms)",
      "Max input bytes",
      "Max output bytes",
      "Max retry attempts",
    ]) {
      fireEvent.change(screen.getByLabelText(label), {
        target: { value: "" },
      });
    }
    fireEvent.change(screen.getByLabelText("Max total cost USD (optional)"), {
      target: { value: "" },
    });
    save();
    await waitFor(() => expect(api.updateGovernancePolicy).toHaveBeenCalled());
    expect(api.updateGovernancePolicy.mock.calls[0][0].budgets).toEqual({
      ...BUDGETS,
      max_total_cost_usd: null,
    });
  });

  it("stores provider security edits and blank server credentials", async () => {
    renderPage();
    await screen.findByText("Add external server");
    fireEvent.click(screen.getByLabelText(/^Admin-only model selection/));
    fireEvent.change(screen.getByPlaceholderText("server_id"), {
      target: { value: "srv-c" },
    });
    fireEvent.change(
      screen.getByPlaceholderText("https://server.example.com/mcp"),
      { target: { value: "https://c.example.com/mcp" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Add server" }));
    save();
    await waitFor(() => expect(api.updateGovernancePolicy).toHaveBeenCalled());
    const payload = api.updateGovernancePolicy.mock.calls[0][0];
    expect(payload.provider_security.admin_only_model_selection).toBe(false);
    expect(payload.external_mcp_servers[0]).toMatchObject({
      server_id: "srv-c",
      auth_header_name: null,
      auth_secret_ref: null,
    });
  });

  it("rebuilds the cached policy if it was dropped while saving", async () => {
    let finish: () => void = () => {};
    api.updateGovernancePolicy.mockImplementation(
      (policy) =>
        new Promise((resolve) => {
          finish = () => resolve(saveResponse(policy));
        }),
    );
    const client = renderPage();
    await screen.findByText("Tool allowlist");
    save();
    expect(
      await screen.findByRole("button", { name: "Saving..." }),
    ).toBeDisabled();

    // A later refetch must not hide what the success handler wrote.
    api.getGovernancePolicy.mockReturnValue(new Promise(() => {}));
    client.removeQueries({ queryKey: queryKeys.admin.governance });
    finish();

    await waitFor(() =>
      expect(client.getQueryData(queryKeys.admin.governance)).toMatchObject({
        organization_id: "org-1",
        warnings: ["Saved with warnings"],
        policy_updated_by_user_id: "u-1",
        mcp_status: { feature_enable_mcp: false, mcp_http_port: 8010 },
        tool_catalog: [],
      }),
    );
  });
});
