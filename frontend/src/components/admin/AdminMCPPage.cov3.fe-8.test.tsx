import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminMCPPage } from "@/components/admin/AdminMCPPage";
import { MCPStatusCard } from "@/components/admin/mcp/mcpShared";
import { MCPToolsCard } from "@/components/admin/mcp/McpPanels";
import { ApiClientError } from "@/lib/api/errors";
import type { MCPStatusResponse, OrgMCPPolicy } from "@/lib/api/mcp";

const mockApi = vi.hoisted(() => ({
  getMCPPolicy: vi.fn(),
  updateMCPPolicy: vi.fn(),
  getMCPStatus: vi.fn(),
  listMCPTools: vi.fn(),
  listMCPAuditEvents: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "user-1",
        email: "admin@example.com",
        organizationId: "org-1",
        organizationName: "Test Org",
        role: "admin",
      },
    },
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));

vi.mock("@/lib/api/mcp", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/mcp")>()),
  getMCPPolicy: () => mockApi.getMCPPolicy(),
  updateMCPPolicy: (req: unknown) => mockApi.updateMCPPolicy(req),
  getMCPStatus: () => mockApi.getMCPStatus(),
  listMCPTools: () => mockApi.listMCPTools(),
  listMCPAuditEvents: () => mockApi.listMCPAuditEvents(),
}));

const policy: OrgMCPPolicy = {
  organization_id: "org-1",
  enabled: false,
  read_only: true,
  allowed_tools: null,
  capabilities_owner: null,
  capabilities_admin: null,
  capabilities_member: null,
  capabilities_viewer: null,
  rate_limit_enabled: true,
  rate_limit_requests: 30,
  rate_limit_window_seconds: 60,
  allowed_resources: null,
  allowed_prompts: null,
  allowed_collections: null,
  allowed_roles: null,
  redact_document_text: true,
  max_chunk_chars: null,
  max_request_bytes: null,
  max_response_bytes: null,
  updated_by_user_id: null,
  updated_at: "2026-06-20T10:00:00Z",
};

const status: MCPStatusResponse = {
  feature_enabled: true,
  auth_required: true,
  transport: "streamable_http",
  server_name: "Rudix MCP Server",
  rate_limit_enabled: false,
  rate_limit_requests: 30,
  rate_limit_window_seconds: 60,
  http_host: "0.0.0.0",
  http_port: 8010,
  http_path: "/mcp",
  dependencies: {},
  failed_dependencies: [],
};

function apiError(httpStatus: number, message: string) {
  return new ApiClientError({
    status: httpStatus,
    code: httpStatus === 403 ? "forbidden" : "unknown_error",
    message,
    details: null,
    requestId: "req-mcp-1",
    userMessage: message,
    actionMessage: null,
    retryable: false,
  });
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AdminMCPPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mockApi.getMCPPolicy.mockResolvedValue(policy);
  mockApi.updateMCPPolicy.mockResolvedValue(policy);
  mockApi.getMCPStatus.mockResolvedValue(status);
  mockApi.listMCPTools.mockResolvedValue({ items: [], total: 0 });
  mockApi.listMCPAuditEvents.mockResolvedValue({ items: [], total: 0 });
});

describe("AdminMCPPage errors and save", () => {
  it("shows the forbidden state with the request id", async () => {
    mockApi.getMCPPolicy.mockRejectedValue(apiError(403, "denied"));
    renderPage();
    expect(
      await screen.findByText("You do not have access to MCP configuration."),
    ).toBeInTheDocument();
    expect(screen.getByText(/req-mcp-1/)).toBeInTheDocument();
    expect(screen.queryByText("Save policy")).toBeNull();
  });

  it("shows other policy failures as an error", async () => {
    mockApi.getMCPPolicy.mockRejectedValue(apiError(500, "Policy store down"));
    renderPage();
    expect(await screen.findByText("Policy store down")).toBeInTheDocument();
    expect(screen.queryByText("Save policy")).toBeNull();
  });

  it("submits edited rate limits and lets the banner be dismissed", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Save policy");

    const requests = screen.getByDisplayValue("30");
    const windowSeconds = screen.getByDisplayValue("60");
    fireEvent.change(requests, { target: { value: "120" } });
    fireEvent.change(windowSeconds, { target: { value: "300" } });
    await user.click(screen.getByRole("button", { name: "Save policy" }));

    expect(await screen.findByText("Policy saved.")).toBeInTheDocument();
    expect(mockApi.updateMCPPolicy).toHaveBeenCalledWith(
      expect.objectContaining({
        rate_limit_requests: 120,
        rate_limit_window_seconds: 300,
        capabilities_owner: null,
      }),
    );
    await user.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("Policy saved.")).toBeNull();
  });

  it("reports an audit event load failure", async () => {
    mockApi.listMCPAuditEvents.mockRejectedValue(
      apiError(500, "Audit unavailable"),
    );
    renderPage();
    expect(await screen.findByText("Audit unavailable")).toBeInTheDocument();
  });
});

describe("MCP summary cards", () => {
  it("lists legacy aliases separately from active tools", () => {
    render(
      <MCPToolsCard
        tools={[
          {
            name: "search",
            public_name: "documents.search",
            description: "Search documents",
            capability: "documents.read",
            deprecated_alias: false,
          },
          {
            name: "search",
            public_name: "search_documents",
            description: "Old name",
            capability: "documents.read",
            deprecated_alias: true,
          },
        ]}
      />,
    );
    expect(screen.getByText("(1 active, 1 legacy)")).toBeInTheDocument();
    expect(screen.getByText("Show 1 legacy aliases")).toBeInTheDocument();
    expect(screen.getByText("search_documents")).toBeInTheDocument();
    expect(screen.getByText("deprecated alias")).toBeInTheDocument();
    expect(screen.queryByText("Old name")).toBeNull();
  });

  it("shows a disabled rate limit, or the window when enabled", async () => {
    const { rerender } = render(<MCPStatusCard status={status} />);
    expect(screen.getByText("Disabled")).toBeInTheDocument();
    rerender(
      <MCPStatusCard status={{ ...status, rate_limit_enabled: true }} />,
    );
    await waitFor(() =>
      expect(screen.getByText("30 req / 60s")).toBeInTheDocument(),
    );
  });
});
