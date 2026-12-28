import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { AdminChatToolsPage } from "@/components/admin/AdminChatToolsPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({ state: {} as unknown, load: vi.fn() }));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: m.state }),
}));
vi.mock("@/lib/api/admin-chat-tools", () => ({
  getChatToolsAvailability: () => m.load(),
}));

const tool = (name: string, over: Record<string, unknown> = {}) => ({
  name,
  purpose: `Purpose of ${name}`,
  required_permission: "documents:read",
  allowed_resource_types: [],
  approval_required: false,
  feature_flag: null,
  required_roles: ["member"],
  feature_available: true,
  org_policy_enabled: true,
  available: false,
  ...over,
});

beforeEach(() => {
  vi.clearAllMocks();
  m.state = { status: "authenticated", session: { role: "owner" } };
  m.load.mockResolvedValue({ feature_enabled: true, tools: [] });
});

it("is closed for people who are not admins", () => {
  m.state = { status: "anonymous", session: null };
  renderWithProviders(<AdminChatToolsPage />);
  expect(screen.getByText("You do not have access")).toBeInTheDocument();
  expect(m.load).not.toHaveBeenCalled();
});

it("says in words why a tool is not available", async () => {
  m.load.mockResolvedValue({
    feature_enabled: false,
    tools: [
      tool("document_search", { available: true }),
      tool("graph_search", {
        feature_available: false,
        feature_flag: "feature_enable_graph_rag",
      }),
      tool("citation_preview", { org_policy_enabled: false }),
      tool("connector_search", { approval_required: true }),
      tool("new_tool"),
    ],
  });
  renderWithProviders(<AdminChatToolsPage />);
  const row = (name: string) =>
    within(screen.getByText(name).closest("tr") as HTMLElement);
  await screen.findByText("Search documents");
  expect(row("Search documents").getByText("Available")).toBeInTheDocument();
  expect(
    row("Search the knowledge graph").getByText("Turned off on this server"),
  ).toBeInTheDocument();
  expect(
    row("Show a source").getByText("Turned off by your rule"),
  ).toBeInTheDocument();
  expect(
    row("Search connected sources").getByText(/^Needs approval/),
  ).toBeInTheDocument();
  expect(row("new tool").getByText("Not available")).toBeInTheDocument();
  expect(row("new tool").getByText("Purpose of new_tool")).toBeInTheDocument();
  expect(
    screen.getByText("FEATURE_ENABLE_CHAT_TOOL_ORCHESTRATION"),
  ).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Columns" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "Server setting" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "Needed permission" }));
  expect(screen.getByText("feature_enable_graph_rag")).toBeInTheDocument();
  expect(row("new tool").getByText("None")).toBeInTheDocument();
  expect(row("new tool").getByText("documents:read")).toBeInTheDocument();
});

it("says when there are no tools", async () => {
  renderWithProviders(<AdminChatToolsPage />);
  expect(await screen.findByText("No tools")).toBeInTheDocument();
  expect(screen.queryByText(/does not choose tools/)).toBeNull();
});

it("shows a failed load and tries again", async () => {
  m.load.mockRejectedValueOnce(apiError(500, "down"));
  renderWithProviders(<AdminChatToolsPage />);
  await screen.findByText("down");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await waitFor(() => expect(m.load).toHaveBeenCalledTimes(2));
});
