import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminMCPPage } from "@/components/admin/AdminMCPPage";
import { renderWithProviders } from "@/test/render";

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
  getMCPPolicy: () =>
    Promise.resolve({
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
    }),
  getMCPStatus: () => Promise.reject(new Error("status down")),
  listMCPTools: () => Promise.reject(new Error("tools down")),
  listMCPAuditEvents: () => Promise.resolve({ items: [], total: 0 }),
}));

describe("AdminMCPPage without a tool list", () => {
  it("keeps the policy usable and lists no tools", async () => {
    renderWithProviders(<AdminMCPPage />);

    expect(
      await screen.findByText("MCP is disabled or no tools are registered."),
    ).toBeInTheDocument();
    expect(screen.getByText("Save policy")).toBeInTheDocument();
  });
});
