import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminChatToolsPage } from "@/components/admin/AdminChatToolsPage";
import type { SessionState } from "@/lib/auth-session";

const mockState = vi.hoisted(() => ({
  role: "admin" as string,
  fetch: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "u",
        email: "a@example.com",
        organizationId: "org-1",
        organizationName: "Org",
        role: mockState.role,
      },
    } as SessionState,
  }),
}));

vi.mock("@/lib/api/admin-chat-tools", () => ({
  getChatToolsAvailability: () => mockState.fetch(),
}));

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AdminChatToolsPage />
    </QueryClientProvider>,
  );
}

const tool = (over: Record<string, unknown>) => ({
  name: "t",
  purpose: "p",
  required_permission: "docs.read",
  allowed_resource_types: [],
  approval_required: false,
  feature_flag: null,
  required_roles: ["admin"],
  feature_available: true,
  org_policy_enabled: true,
  available: true,
  ...over,
});

describe("AdminChatToolsPage", () => {
  beforeEach(() => {
    mockState.role = "admin";
    mockState.fetch.mockReset();
  });

  it("is forbidden for non-admin roles without fetching", () => {
    mockState.role = "member";
    renderPage();
    expect(mockState.fetch).not.toHaveBeenCalled();
    expect(screen.queryByText("Chat Tool Availability")).toBeNull();
  });

  it("shows an error state on generic failures", async () => {
    mockState.fetch.mockRejectedValue(new Error("boom"));
    renderPage();
    expect(
      await screen.findByText("Failed to load chat tool availability."),
    ).toBeInTheDocument();
  });

  it("treats 403 responses as forbidden rather than a generic error", async () => {
    mockState.fetch.mockRejectedValue({ status: 403 });
    renderPage();
    await waitFor(() => expect(mockState.fetch).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.queryByText(/Loading/i)).not.toBeInTheDocument(),
    );
    expect(
      screen.queryByText("Failed to load chat tool availability."),
    ).toBeNull();
    expect(screen.queryByText("Chat Tool Availability")).toBeNull();
  });

  it("shows the empty state when no data is returned", async () => {
    mockState.fetch.mockResolvedValue(null);
    renderPage();
    expect(
      await screen.findByText("No tool availability data."),
    ).toBeInTheDocument();
  });

  it("renders tools with status reasons and disabled orchestration notice", async () => {
    mockState.fetch.mockResolvedValue({
      organization_id: "org-1",
      feature_enabled: false,
      tools: [
        tool({ name: "ok_tool", feature_flag: "FLAG_X" }),
        tool({
          name: "no_feature",
          available: false,
          feature_available: false,
        }),
        tool({
          name: "no_policy",
          available: false,
          org_policy_enabled: false,
        }),
      ],
    });
    renderPage();
    expect(await screen.findByText("ok_tool")).toBeInTheDocument();
    expect(screen.getByText("OFF")).toBeInTheDocument();
    expect(
      screen.getByText(/FEATURE_ENABLE_CHAT_TOOL_ORCHESTRATION=false/),
    ).toBeInTheDocument();
    expect(screen.getByText("FLAG_X")).toBeInTheDocument();
    expect(screen.getAllByText("none")).toHaveLength(2);
    expect(screen.getAllByText("Available")).toHaveLength(1);
    expect(screen.getAllByText("Unavailable")).toHaveLength(2);
    expect(screen.getByText("Feature disabled")).toBeInTheDocument();
    expect(screen.getByText("Disabled by policy")).toBeInTheDocument();
  });

  it("shows ON when orchestration is enabled", async () => {
    mockState.fetch.mockResolvedValue({
      organization_id: "org-1",
      feature_enabled: true,
      tools: [],
    });
    renderPage();
    expect(await screen.findByText("ON")).toBeInTheDocument();
    expect(screen.queryByText(/FEATURE_ENABLE_CHAT/)).toBeNull();
  });
});
