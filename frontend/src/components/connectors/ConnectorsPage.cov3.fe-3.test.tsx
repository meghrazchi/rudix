import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectorsPage } from "@/components/connectors/ConnectorsPage";
import type { ConnectorConnectionSummary } from "@/lib/api/connectors";
import { queryKeys } from "@/lib/api/query";

const mockApi = vi.hoisted(() => ({
  listProviders: vi.fn(),
  listConnectorConnections: vi.fn(),
  deleteConnectorConnection: vi.fn(),
}));

vi.mock("@/lib/api/connector-providers", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/connector-providers")>();
  return {
    ...actual,
    listProviders: (...args: unknown[]) => mockApi.listProviders(...args),
  };
});

vi.mock("@/lib/api/connectors", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/connectors")>();
  return {
    ...actual,
    listConnectorConnections: (...args: unknown[]) =>
      mockApi.listConnectorConnections(...args),
    deleteConnectorConnection: (...args: unknown[]) =>
      mockApi.deleteConnectorConnection(...args),
  };
});

vi.mock("@/components/help/ContextualHelpLink", () => ({
  ContextualHelpLink: () => null,
}));

function makeConnection(
  overrides: Partial<ConnectorConnectionSummary> = {},
): ConnectorConnectionSummary {
  return {
    id: "conn-1",
    provider_key: "confluence",
    provider: {
      key: "confluence",
      display_name: "Confluence",
    } as ConnectorConnectionSummary["provider"],
    display_name: "Engineering Confluence",
    external_account_id: "site-1",
    collection_id: null,
    status: "active",
    auth_config: {},
    last_sync_at: null,
    error_message: null,
    source_count: 0,
    indexed_document_count: 0,
    sync_job_count: 0,
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-01T00:00:00Z",
    ...overrides,
  };
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ConnectorsPage />
    </QueryClientProvider>,
  );
  return client;
}

beforeEach(() => {
  vi.clearAllMocks();
  mockApi.listProviders.mockResolvedValue({
    items: [{ key: "confluence", display_name: "Confluence" }],
    total: 1,
  });
  mockApi.listConnectorConnections.mockResolvedValue({
    items: [makeConnection()],
    total: 1,
  });
  mockApi.deleteConnectorConnection.mockResolvedValue({});
});

describe("ConnectorsPage rows", () => {
  it("labels a connection without account or sync and with an unknown status", async () => {
    mockApi.listConnectorConnections.mockResolvedValue({
      items: [
        makeConnection({
          external_account_id: null,
          status: "revoked",
          provider_key: "unlisted",
        }),
      ],
      total: 1,
    });
    renderPage();

    const row = (
      await screen.findByRole("link", { name: "Engineering Confluence" })
    ).closest("tr") as HTMLElement;
    expect(within(row).getByText("Confluence")).toBeInTheDocument();
    expect(within(row).getByText("Never")).toBeInTheDocument();
    expect(within(row).getAllByText("Needs attention").length).toBeGreaterThan(
      0,
    );
    expect(within(row).queryByText(/Account/)).toBeNull();
  });

  it("scrolls to the catalog from the primary button", async () => {
    mockApi.listConnectorConnections.mockResolvedValue({
      items: [],
      total: 0,
    });
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    renderPage();

    await userEvent.click(
      await screen.findByRole("button", { name: "Add source" }),
    );
    expect(scrollIntoView).toHaveBeenCalledWith({ behavior: "smooth" });
  });
});

describe("ConnectorsPage delete", () => {
  // Only the first load answers, so a refetch cannot mask the rollback.
  beforeEach(() => {
    mockApi.listConnectorConnections
      .mockReset()
      .mockReturnValue(new Promise(() => {}))
      .mockResolvedValueOnce({ items: [makeConnection()], total: 1 });
  });

  async function askToDelete() {
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Actions for Engineering Confluence",
      }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Delete source" }),
    );
    return within(screen.getByRole("dialog"));
  }

  it("does nothing when the confirmation is declined", async () => {
    renderPage();
    const dialog = await askToDelete();
    expect(
      dialog.getByText(
        'Delete connected source "Engineering Confluence"? This will disconnect it from Rudix.',
      ),
    ).toBeInTheDocument();
    await userEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(mockApi.deleteConnectorConnection).not.toHaveBeenCalled();
  });

  it("restores the row and says why when the delete fails", async () => {
    let reject: (error: Error) => void = () => {};
    mockApi.deleteConnectorConnection.mockReturnValue(
      new Promise((_resolve, r) => {
        reject = r;
      }),
    );
    renderPage();
    const dialog = await askToDelete();
    await userEvent.click(
      dialog.getByRole("button", { name: "Delete source" }),
    );

    // optimistic removal
    await waitFor(() =>
      expect(
        screen.queryByText("Engineering Confluence"),
      ).not.toBeInTheDocument(),
    );
    reject(new Error("delete failed"));
    expect(
      await screen.findByText("Engineering Confluence"),
    ).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent("delete failed");
  });

  it("still deletes when the cached list is already gone", async () => {
    mockApi.deleteConnectorConnection.mockRejectedValue(new Error("nope"));
    const client = renderPage();
    const dialog = await askToDelete();
    client.removeQueries({ queryKey: queryKeys.connectorConnections });
    await userEvent.click(
      dialog.getByRole("button", { name: "Delete source" }),
    );

    await waitFor(() =>
      expect(mockApi.deleteConnectorConnection).toHaveBeenCalledWith("conn-1"),
    );
    // nothing to roll back to, so the cache is not filled with a stale list
    expect(client.getQueryData(queryKeys.connectorConnections)).toBeUndefined();
  });
});
