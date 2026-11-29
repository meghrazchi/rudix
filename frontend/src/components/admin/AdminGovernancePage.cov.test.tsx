import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminGovernancePage } from "@/components/admin/AdminGovernancePage";
import type { SessionState } from "@/lib/auth-session";

const mockState = vi.hoisted(() => ({
  authState: { status: "unauthenticated", session: null } as SessionState,
}));

const api = vi.hoisted(() => ({
  getGovernancePolicy: vi.fn(),
  updateGovernancePolicy: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: mockState.authState,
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
  max_total_tokens: null,
  max_total_cost_usd: null,
};

const SERVER = {
  server_id: "srv-a",
  enabled: true,
  transport: "streamable_http",
  base_url: "https://a.example.com/mcp",
  auth_type: "bearer",
  auth_header_name: null,
  auth_secret_ref: null,
  allow_tools: ["t1", "t2"],
  read_only_tools: [],
  side_effect_tools: [],
  required_roles: ["admin"],
  expose_on_mcp_surface: false,
  approval_required_for_side_effect: true,
};

function policyResponse(over: Record<string, unknown> = {}) {
  return {
    organization_id: "org-1",
    policy: {
      agentic_mode_enabled: true,
      mcp_exposure_enabled: false,
      allow_side_effect_tools: false,
      allowed_tool_names: ["documents.delete"],
      budgets: BUDGETS,
      external_mcp_servers: [SERVER],
    },
    mcp_status: {
      feature_enable_mcp: true,
      mcp_transport: "streamable_http",
      mcp_http_path: "/mcp",
      mcp_http_host: "0.0.0.0",
      mcp_http_port: 8010,
      mcp_auth_required: false,
      mcp_rate_limit_enabled: false,
      feature_enable_external_mcp_connectors: true,
      configured_global_external_servers: 3,
    },
    tool_catalog: [
      {
        name: "search_documents",
        capability: "documents.read",
        effect_policy: "read_only",
        surfaces: ["api", "mcp"],
        required_roles: ["owner"],
        approval_required: false,
      },
      {
        name: "documents.delete",
        capability: "documents.delete",
        effect_policy: "side_effect",
        surfaces: ["api"],
        required_roles: ["owner"],
        approval_required: true,
      },
    ],
    warnings: ["Side effects enabled"],
    ...over,
  };
}

function setRole(role: string) {
  mockState.authState = {
    status: "authenticated",
    session: {
      userId: "u-1",
      email: "a@example.com",
      role,
      organizationId: "org-1",
      organizationName: "Org",
      accessToken: "t",
    },
  } as unknown as SessionState;
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminGovernancePage />
    </QueryClientProvider>,
  );
}

function savedPayload() {
  return api.updateGovernancePolicy.mock.calls.at(-1)![0];
}

describe("AdminGovernancePage coverage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setRole("owner");
    api.getGovernancePolicy.mockResolvedValue(policyResponse());
    api.updateGovernancePolicy.mockImplementation(async (payload) => ({
      organization_id: "org-1",
      policy: payload,
      warnings: [],
      updated_at: "2026-06-01T00:00:00Z",
      updated_by_user_id: "u-1",
      audit_recorded: true,
      changed_fields: [],
    }));
  });

  it("shows forbidden when the API denies access", async () => {
    api.getGovernancePolicy.mockRejectedValue({ status: 403 });
    renderPage();
    expect(
      await screen.findByText("Governance settings unavailable"),
    ).toBeInTheDocument();
  });

  // Regression: a failed initial load leaves the policy null; it must reach the
  // ErrorState branch instead of staying on the loading state.
  it("shows an error state when the initial load fails", async () => {
    api.getGovernancePolicy.mockRejectedValue(new Error("boom"));
    renderPage();
    expect(
      await screen.findByText("Unable to load governance settings"),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Loading governance settings"),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();
  });

  it("renders warnings, MCP status and servers", async () => {
    renderPage();
    expect(await screen.findByText("Side effects enabled")).toBeInTheDocument();
    expect(screen.getByText("0.0.0.0:8010/mcp")).toBeInTheDocument();
    expect(screen.getByText("Enabled (3 global)")).toBeInTheDocument();
    expect(screen.getByText("1 configured")).toBeInTheDocument();
    expect(screen.getByText("srv-a")).toBeInTheDocument();
    expect(screen.getByText(/allow_tools=t1, t2/)).toBeInTheDocument();
    expect(screen.getByText(/secret_ref=n\/a/)).toBeInTheDocument();
  });

  it("shows MCP unavailable when no status is returned", async () => {
    api.getGovernancePolicy.mockResolvedValue(
      policyResponse({ mcp_status: undefined }),
    );
    renderPage();
    expect(
      await screen.findByText("MCP status unavailable"),
    ).toBeInTheDocument();
  });

  it("saves toggled policy flags and tool allowlist changes", async () => {
    renderPage();
    await screen.findByText("Tool allowlist");
    fireEvent.click(screen.getByLabelText("Enable agentic mode"));
    fireEvent.click(
      screen.getByLabelText("Allow MCP exposure for this organization"),
    );
    fireEvent.click(screen.getByLabelText("Allow side-effect tools"));
    fireEvent.click(screen.getByLabelText(/search_documents/));
    fireEvent.click(screen.getByLabelText(/documents\.delete/));
    fireEvent.click(
      screen.getByRole("button", { name: "Save governance policy" }),
    );
    await waitFor(() => expect(api.updateGovernancePolicy).toHaveBeenCalled());
    const p = savedPayload();
    expect(p.agentic_mode_enabled).toBe(false);
    expect(p.mcp_exposure_enabled).toBe(true);
    expect(p.allow_side_effect_tools).toBe(true);
    expect(p.allowed_tool_names).toEqual(["search_documents"]);
    expect(p.side_effect_warning_acknowledged).toBe(false);
  });

  it("requires acknowledging side-effect tools and sends the flag", async () => {
    renderPage();
    const ack = await screen.findByLabelText(
      /I acknowledge side-effect tools can modify data/,
    );
    fireEvent.click(ack);
    fireEvent.click(
      screen.getByRole("button", { name: "Save governance policy" }),
    );
    await waitFor(() => expect(api.updateGovernancePolicy).toHaveBeenCalled());
    expect(savedPayload().side_effect_warning_acknowledged).toBe(true);
    // acknowledgement is reset after a successful save
    await waitFor(() =>
      expect(
        screen.getByLabelText(
          /I acknowledge side-effect tools can modify data/,
        ),
      ).not.toBeChecked(),
    );
  });

  it("hides the acknowledgement when no side-effect tool is allowed", async () => {
    api.getGovernancePolicy.mockResolvedValue(
      policyResponse({
        policy: {
          ...policyResponse().policy,
          allowed_tool_names: ["search_documents"],
        },
      }),
    );
    renderPage();
    await screen.findByText("Tool allowlist");
    expect(
      screen.queryByLabelText(/I acknowledge side-effect tools/),
    ).not.toBeInTheDocument();
  });

  it("edits budgets, keeping previous values for invalid input", async () => {
    renderPage();
    await screen.findByText("Budgets");
    fireEvent.change(screen.getByLabelText("Max steps"), {
      target: { value: "20" },
    });
    fireEvent.change(screen.getByLabelText("Max tool calls / run"), {
      target: { value: "abc" },
    });
    fireEvent.change(screen.getByLabelText("Max tool timeout (ms)"), {
      target: { value: "9000" },
    });
    fireEvent.change(screen.getByLabelText("Max input bytes"), {
      target: { value: "100" },
    });
    fireEvent.change(screen.getByLabelText("Max output bytes"), {
      target: { value: "200" },
    });
    fireEvent.change(screen.getByLabelText("Max retry attempts"), {
      target: { value: "3" },
    });
    fireEvent.change(screen.getByLabelText("Max total tokens (optional)"), {
      target: { value: "5000" },
    });
    fireEvent.change(screen.getByLabelText("Max total cost USD (optional)"), {
      target: { value: "2.5" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Save governance policy" }),
    );
    await waitFor(() => expect(api.updateGovernancePolicy).toHaveBeenCalled());
    expect(savedPayload().budgets).toEqual({
      max_steps: 20,
      max_tool_calls_per_run: 30,
      max_tool_timeout_ms: 9000,
      max_tool_input_bytes: 100,
      max_tool_output_bytes: 200,
      max_tool_retry_attempts: 3,
      max_total_tokens: 5000,
      max_total_cost_usd: 2.5,
    });
  });

  it("clears optional budgets when emptied or invalid", async () => {
    api.getGovernancePolicy.mockResolvedValue(
      policyResponse({
        policy: {
          ...policyResponse().policy,
          budgets: { ...BUDGETS, max_total_tokens: 10, max_total_cost_usd: 1 },
        },
      }),
    );
    renderPage();
    await screen.findByText("Budgets");
    fireEvent.change(screen.getByLabelText("Max total tokens (optional)"), {
      target: { value: "  " },
    });
    fireEvent.change(screen.getByLabelText("Max total cost USD (optional)"), {
      target: { value: "x" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Save governance policy" }),
    );
    await waitFor(() => expect(api.updateGovernancePolicy).toHaveBeenCalled());
    expect(savedPayload().budgets.max_total_tokens).toBeNull();
    expect(savedPayload().budgets.max_total_cost_usd).toBeNull();
  });

  it("adds an external server with parsed lists and ignores incomplete input", async () => {
    renderPage();
    await screen.findByText("Add external server");
    const addBtn = screen.getByRole("button", { name: "Add server" });
    fireEvent.click(addBtn);
    expect(screen.getByText("1 configured")).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText("server_id"), {
      target: { value: " srv-b " },
    });
    fireEvent.click(addBtn);
    expect(screen.getByText("1 configured")).toBeInTheDocument();

    fireEvent.change(
      screen.getByPlaceholderText("https://server.example.com/mcp"),
      {
        target: { value: "https://b.example.com/mcp" },
      },
    );
    fireEvent.change(screen.getByDisplayValue("auth: none"), {
      target: { value: "header" },
    });
    fireEvent.change(screen.getByPlaceholderText("secret ref"), {
      target: { value: "vault://b" },
    });
    fireEvent.change(
      screen.getByPlaceholderText("auth header name (optional)"),
      { target: { value: "X-Key" } },
    );
    fireEvent.change(screen.getByPlaceholderText("allow tools (comma list)"), {
      target: { value: "a, b ,, c" },
    });
    fireEvent.click(screen.getByLabelText("Enabled"));
    fireEvent.click(screen.getByLabelText("Expose on MCP surface"));
    fireEvent.click(
      screen.getByLabelText("Require approvals for side effects"),
    );
    fireEvent.click(addBtn);
    expect(screen.getByText("2 configured")).toBeInTheDocument();
    // form resets after adding
    expect(screen.getByPlaceholderText("server_id")).toHaveValue("");

    fireEvent.click(
      screen.getByRole("button", { name: "Save governance policy" }),
    );
    await waitFor(() => expect(api.updateGovernancePolicy).toHaveBeenCalled());
    const added = savedPayload().external_mcp_servers.find(
      (s: { server_id: string }) => s.server_id === "srv-b",
    );
    expect(added).toMatchObject({
      base_url: "https://b.example.com/mcp",
      auth_type: "header",
      auth_header_name: "X-Key",
      auth_secret_ref: "vault://b",
      allow_tools: ["a", "b", "c"],
      required_roles: ["owner", "admin"],
      enabled: false,
      expose_on_mcp_surface: true,
      approval_required_for_side_effect: false,
    });
  });

  it("removes a server and resets the draft", async () => {
    renderPage();
    await screen.findByText("srv-a");
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(screen.getByText("No external MCP servers")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Reset" }));
    expect(screen.getByText("No external MCP servers")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Enable agentic mode"));
    fireEvent.click(screen.getByRole("button", { name: "Reset" }));
    expect(screen.getByLabelText("Enable agentic mode")).not.toBeChecked();
  });

  it("surfaces a save error", async () => {
    api.updateGovernancePolicy.mockRejectedValue(new Error("save failed"));
    renderPage();
    await screen.findByText("Tool allowlist");
    fireEvent.click(
      screen.getByRole("button", { name: "Save governance policy" }),
    );
    expect(
      await screen.findByText("Unable to save governance policy"),
    ).toBeInTheDocument();
  });
});
