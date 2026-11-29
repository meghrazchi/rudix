import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  ConnectorsPage,
  providerPresentation,
} from "@/components/connectors/ConnectorsPage";
import type { ConnectorConnectionSummary } from "@/lib/api/connectors";
import { queryKeys } from "@/lib/api/query";

const mockApi = vi.hoisted(() => ({
  listProviders: vi.fn(),
  listConnectorConnections: vi.fn(),
  deleteConnectorConnection: vi.fn(),
  push: vi.fn(),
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

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockApi.push }),
}));

vi.mock("@/components/help/ContextualHelpLink", () => ({
  ContextualHelpLink: () => null,
}));
vi.mock("@/components/onboarding/OnboardingCtaBanner", () => ({
  OnboardingCtaBanner: () => null,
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
  vi.spyOn(window, "confirm").mockReturnValue(true);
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

describe("providerPresentation", () => {
  it("uses a question mark for a blank unknown provider name", () => {
    expect(providerPresentation("mystery", "   ")).toEqual({
      brandColor: "#5d58a8",
      initial: "?",
    });
  });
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

    expect(await screen.findByText("Provider: unlisted")).toBeInTheDocument();
    expect(screen.getByText("Never")).toBeInTheDocument();
    expect(screen.getByText("Unknown")).toBeInTheDocument();
    expect(screen.getByText("ERROR")).not.toHaveAttribute("title");
    expect(screen.getByText("U")).toBeInTheDocument();
  });

  it("opens the setup route from a connected catalog card", async () => {
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Add another" }),
    );
    expect(mockApi.push).toHaveBeenCalledWith("/connectors/new/confluence");
  });

  it("scrolls to the catalog from the empty table", async () => {
    mockApi.listConnectorConnections.mockResolvedValue({
      items: [],
      total: 0,
    });
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    renderPage();

    await userEvent.click(
      await screen.findByRole("button", { name: "Browse the catalog below" }),
    );
    expect(scrollIntoView).toHaveBeenCalledWith({ behavior: "smooth" });
  });

  it("retries a failed catalog load", async () => {
    mockApi.listProviders.mockRejectedValueOnce(new Error("offline"));
    renderPage();

    const alert = await screen.findByRole("alert");
    await userEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(
      await screen.findByRole("button", { name: "Add another" }),
    ).toBeInTheDocument();
    expect(mockApi.listProviders).toHaveBeenCalledTimes(2);
  });
});

describe("ConnectorsPage delete", () => {
  const deleteName = "Delete connected source Engineering Confluence";

  // Only the first load answers, so a refetch cannot mask the rollback.
  beforeEach(() => {
    mockApi.listConnectorConnections
      .mockReset()
      .mockReturnValue(new Promise(() => {}))
      .mockResolvedValueOnce({ items: [makeConnection()], total: 1 });
  });

  it("does nothing when the confirmation is declined", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: deleteName }),
    );
    expect(window.confirm).toHaveBeenCalledWith(
      'Delete connected source "Engineering Confluence"? This will disconnect it from Rudix.',
    );
    expect(mockApi.deleteConnectorConnection).not.toHaveBeenCalled();
  });

  it("restores the row when the delete fails", async () => {
    let reject: (error: Error) => void = () => {};
    mockApi.deleteConnectorConnection.mockReturnValue(
      new Promise((_resolve, r) => {
        reject = r;
      }),
    );
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: deleteName }),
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
  });

  it("still deletes when the cached list is already gone", async () => {
    mockApi.deleteConnectorConnection.mockRejectedValue(new Error("nope"));
    const client = renderPage();
    vi.mocked(window.confirm).mockImplementation(() => {
      client.removeQueries({ queryKey: queryKeys.connectorConnections });
      return true;
    });

    await userEvent.click(
      await screen.findByRole("button", { name: deleteName }),
    );

    await waitFor(() =>
      expect(mockApi.deleteConnectorConnection).toHaveBeenCalledWith("conn-1"),
    );
    // nothing to roll back to, so the cache is not filled with a stale list
    expect(client.getQueryData(queryKeys.connectorConnections)).toBeUndefined();
  });
});
