import { fireEvent, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  params: new URLSearchParams(),
  list: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/chat",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => mocks.params,
}));
vi.mock("@/lib/api/connectors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/connectors")>()),
  listAvailableConnectorConnections: () => mocks.list(),
}));

import { ConnectedSourcesPage } from "@/components/connectors/ConnectedSourcesPage";
import { ConnectedSources } from "@/components/layout/shell/ConnectedSources";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { renderWithProviders } from "@/test/render";

function source(id: string, over: Record<string, unknown> = {}) {
  return {
    id,
    display_name: `Source ${id}`,
    provider: { key: "jira", display_name: "Jira" },
    status: "active",
    error_message: null,
    indexed_document_count: 12,
    last_sync_at: "2026-05-20T10:00:00Z",
    ...over,
  };
}

const session = (role: AuthenticatedSession["role"]): AuthenticatedSession => ({
  userId: "u1",
  email: "u@example.com",
  role,
  organizationId: "org-1",
  organizationName: "Org",
});

beforeEach(() => {
  mocks.params = new URLSearchParams();
  mocks.list.mockReset();
});

describe("connected sources in the sidebar", () => {
  it("lists at most five, says the status in words and links to a scoped chat", async () => {
    mocks.params = new URLSearchParams("connection_id=b");
    mocks.list.mockResolvedValue({
      items: [
        source("a"),
        source("b", { error_message: "expired" }),
        source("c", { status: "disabled" }),
        source("d", { status: "error" }),
        source("e"),
        source("f"),
      ],
    });
    const onNavigate = vi.fn();
    renderWithProviders(
      <ConnectedSources canManage={false} onNavigate={onNavigate} />,
    );
    const list = await screen.findByRole("list", { name: "Connected sources" });
    expect(
      within(list)
        .getAllByRole("link")
        .map((link) => link.getAttribute("aria-label")),
    ).toEqual([
      "Ask in Source a, connected",
      "Ask in Source b, needs attention",
      "Ask in Source c, paused",
      "Ask in Source d, needs attention",
      "Ask in Source e, connected",
    ]);
    const second = within(list).getAllByRole("link")[1];
    expect(second).toHaveAttribute("href", "/chat?connection_id=b");
    expect(second).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("link", { name: "Show all (6)" })).toHaveAttribute(
      "href",
      "/connectors",
    );
    expect(screen.queryByRole("link", { name: "Add source" })).toBeNull();
    fireEvent.click(second);
    expect(onNavigate).toHaveBeenCalledTimes(1);
  });

  it("offers add and manage to those who may, also without sources", async () => {
    mocks.list.mockResolvedValue({ items: [] });
    renderWithProviders(<ConnectedSources canManage />);
    expect(
      await screen.findByText("No sources connected yet"),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Add source" })).toHaveAttribute(
      "href",
      "/admin/sources/connectors#catalog",
    );
    expect(
      screen.getByRole("link", { name: "Manage sources" }),
    ).toHaveAttribute("href", "/admin/sources/connectors");
  });

  it("keeps loading and a failure inside the list", async () => {
    mocks.list.mockRejectedValueOnce(new Error("down"));
    mocks.list.mockResolvedValue({ items: [source("a")] });
    renderWithProviders(<ConnectedSources canManage={false} />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading sources");
    expect(
      await screen.findByText(/Sources could not be loaded/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("link", { name: "Ask in Source a, connected" }),
    ).toBeInTheDocument();
  });
});

describe("connected sources page", () => {
  it("lists every source with status, size and last sync", async () => {
    mocks.list.mockResolvedValue({
      items: [source("a"), source("b", { last_sync_at: null })],
    });
    renderWithProviders(<ConnectedSourcesPage />, {
      session: session("member"),
    });
    const row = (await screen.findByText("Source b")).closest("tr");
    expect(row).toHaveTextContent("connected");
    expect(row).toHaveTextContent("12");
    expect(row).toHaveTextContent("Not synced yet");
    expect(
      within(row as HTMLElement).getByRole("link", {
        name: "Ask in this source",
      }),
    ).toHaveAttribute("href", "/chat?connection_id=b");
    expect(screen.queryByRole("link", { name: "Add source" })).toBeNull();

    // Every sortable column has a value to sort by.
    for (const name of ["Source", "Status", "Documents", "Last sync"]) {
      fireEvent.click(screen.getByRole("button", { name: new RegExp(name) }));
    }
    expect(screen.getAllByRole("row")).toHaveLength(3);
  });

  it("shows management to admins and recovers from an error", async () => {
    mocks.list.mockRejectedValueOnce(new Error("down"));
    mocks.list.mockResolvedValue({ items: [] });
    renderWithProviders(<ConnectedSourcesPage />, {
      session: session("admin"),
    });
    expect(screen.getByRole("link", { name: "Add source" })).toHaveAttribute(
      "href",
      "/admin/sources/connectors#catalog",
    );
    fireEvent.click(
      await screen.findByRole("button", { name: /retry|again/i }),
    );
    expect(
      await screen.findByText("No sources connected yet"),
    ).toBeInTheDocument();
  });
});
