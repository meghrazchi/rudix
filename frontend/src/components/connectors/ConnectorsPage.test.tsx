import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectorsPage } from "@/components/connectors/ConnectorsPage";
import type { ProviderSummary } from "@/lib/api/connector-providers";
import type {
  ConnectorConnectionSummary,
  ConnectorConnectionsListResponse,
} from "@/lib/api/connectors";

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

function makeProvider(
  overrides: Partial<ProviderSummary> = {},
): ProviderSummary {
  return {
    key: "confluence",
    display_name: "Confluence",
    enabled_by_default: true,
    has_oauth: true,
    is_prepared: true,
    capabilities: {
      auth_type: "oauth2",
      capabilities: ["delta_sync", "attachments", "comments", "acls"],
      rate_limits: [],
      export_formats: [],
      max_page_size: 100,
      notes: null,
    },
    config_schema: {
      type: "object",
      properties: {
        site_url: { type: "string", format: "uri" },
      },
      required: ["site_url"],
      additionalProperties: false,
    },
    ...overrides,
  };
}

// The four providers the backend registry advertises (R09-06).
const REGISTERED_PROVIDERS: Partial<ProviderSummary>[] = [
  { key: "confluence", display_name: "Confluence" },
  { key: "google_drive", display_name: "Google Drive" },
  {
    key: "microsoft-sharepoint-onedrive",
    display_name: "Microsoft SharePoint / OneDrive",
  },
  { key: "notion", display_name: "Notion" },
];

function makeConnection(
  overrides: Partial<ConnectorConnectionSummary> = {},
): ConnectorConnectionSummary {
  return {
    id: "conn-1",
    provider_key: "confluence",
    provider: makeProvider(),
    display_name: "Engineering Confluence",
    external_account_id: "confluence-site-1",
    collection_id: null,
    status: "active",
    auth_config: { provider_key: "confluence", space_keys: ["ENG"] },
    last_sync_at: new Date().toISOString(),
    error_message: null,
    source_count: 3,
    indexed_document_count: 8,
    sync_job_count: 2,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    ...overrides,
  };
}

function makeConnectionsResponse(
  connections: ConnectorConnectionSummary[],
): ConnectorConnectionsListResponse {
  return { items: connections, total: connections.length };
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <ConnectorsPage />
    </QueryClientProvider>,
  );
}

/** The catalog row that holds a description. */
async function catalogRow(description: string): Promise<HTMLElement> {
  return (await screen.findByText(description)).closest("li") as HTMLElement;
}

describe("ConnectorsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApi.listProviders.mockResolvedValue({
      items: REGISTERED_PROVIDERS.map((provider) => makeProvider(provider)),
      total: REGISTERED_PROVIDERS.length,
    });
    mockApi.listConnectorConnections.mockResolvedValue(
      makeConnectionsResponse([makeConnection()]),
    );
    mockApi.deleteConnectorConnection.mockResolvedValue({});
  });

  it("renders the connector catalog and connection table", async () => {
    renderPage();
    const table = await screen.findByRole("table", {
      name: "Connected sources",
    });
    expect(
      within(table).getByRole("link", { name: "Engineering Confluence" }),
    ).toHaveAttribute("href", "/connectors/conn-1");
    expect(
      screen.getByRole("heading", { name: "Add a source" }),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("heading", { name: /^Confluence/ }),
    ).toBeInTheDocument();
  });

  it.each([
    [
      "Confluence",
      "Import wiki pages, team spaces, and technical documents.",
      "confluence",
    ],
    [
      "Google Drive",
      "Index Docs, Sheets, and shared corporate drive folders.",
      "google_drive",
    ],
    [
      "Microsoft SharePoint / OneDrive",
      "Connect Microsoft 365 sites, document libraries, and OneDrive files.",
      "microsoft-sharepoint-onedrive",
    ],
  ])("links %s in the catalog to its setup", async (name, text, key) => {
    mockApi.listConnectorConnections.mockResolvedValue(
      makeConnectionsResponse([]),
    );
    renderPage();
    const row = await catalogRow(text);
    expect(within(row).getByText(name)).toBeInTheDocument();
    expect(
      within(row).getByRole("link", { name: `Connect ${name}` }),
    ).toHaveAttribute("href", `/connectors/new/${key}`);
  });

  it("deletes an active connected source", async () => {
    mockApi.listConnectorConnections
      .mockResolvedValueOnce(makeConnectionsResponse([makeConnection()]))
      .mockResolvedValueOnce(makeConnectionsResponse([]));

    renderPage();

    const user = userEvent.setup();
    await user.click(
      await screen.findByRole("button", {
        name: "Actions for Engineering Confluence",
      }),
    );
    await user.click(screen.getByRole("button", { name: "Delete source" }));
    expect(mockApi.deleteConnectorConnection).not.toHaveBeenCalled();
    await user.click(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: "Delete source",
      }),
    );

    await waitFor(() => {
      expect(mockApi.deleteConnectorConnection).toHaveBeenCalledWith("conn-1");
      expect(
        screen.queryByText("Engineering Confluence"),
      ).not.toBeInTheDocument();
    });
  });

  it("shows paused connections in the table", async () => {
    mockApi.listConnectorConnections.mockResolvedValue(
      makeConnectionsResponse([
        makeConnection({
          id: "conn-2",
          status: "paused",
          display_name: "Paused Confluence",
        }),
      ]),
    );

    renderPage();

    await waitFor(() => {
      expect(screen.getByText("Paused Confluence")).toBeInTheDocument();
      expect(screen.getAllByText("Paused").length).toBeGreaterThan(0);
    });
  });

  it("shows error connections in the table with error badge", async () => {
    mockApi.listConnectorConnections.mockResolvedValue(
      makeConnectionsResponse([
        makeConnection({
          id: "conn-3",
          status: "error",
          display_name: "Broken Confluence",
          error_message: "Token expired",
        }),
      ]),
    );

    renderPage();

    await waitFor(() => {
      expect(screen.getByText("Broken Confluence")).toBeInTheDocument();
      expect(screen.getAllByText("Needs attention").length).toBeGreaterThan(0);
      expect(screen.getByText("Token expired")).toBeInTheDocument();
    });
  });

  it("counts all connections including paused and error in the table", async () => {
    mockApi.listConnectorConnections.mockResolvedValue(
      makeConnectionsResponse([
        makeConnection({
          id: "conn-a",
          status: "active",
          display_name: "Active Source",
        }),
        makeConnection({
          id: "conn-b",
          status: "paused",
          display_name: "Paused Source",
        }),
        makeConnection({
          id: "conn-c",
          status: "error",
          display_name: "Error Source",
        }),
      ]),
    );

    renderPage();

    await waitFor(() => {
      expect(screen.getByText("Active Source")).toBeInTheDocument();
      expect(screen.getByText("Paused Source")).toBeInTheDocument();
      expect(screen.getByText("Error Source")).toBeInTheDocument();
    });
  });

  it("says how many sources need attention", async () => {
    mockApi.listConnectorConnections.mockResolvedValue(
      makeConnectionsResponse([
        makeConnection({ id: "conn-ok", status: "active" }),
        makeConnection({
          id: "conn-fail",
          status: "error",
          display_name: "Broken Confluence",
          error_message: "Token expired",
        }),
      ]),
    );
    renderPage();
    expect(
      await screen.findByText("1 source needs attention"),
    ).toBeInTheDocument();
  });

  it("does not mention attention when every source works", async () => {
    renderPage();
    await screen.findByText("Engineering Confluence");
    expect(screen.queryByText(/needs? attention/i)).not.toBeInTheDocument();
  });

  it("offers uploads and the catalog when no connections exist", async () => {
    mockApi.listConnectorConnections.mockResolvedValue(
      makeConnectionsResponse([]),
    );
    renderPage();
    expect(
      await screen.findByText("No sources connected yet."),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Upload documents instead" }),
    ).toHaveAttribute("href", "/documents");
  });

  it("offers a retry when the connections fail to load", async () => {
    mockApi.listConnectorConnections.mockRejectedValueOnce(new Error("down"));
    renderPage();
    expect(await screen.findByText("down")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(
      await screen.findByText("Engineering Confluence"),
    ).toBeInTheDocument();
  });

  it("offers another connection for a provider that is already connected", async () => {
    renderPage();
    const row = await catalogRow(
      "Import wiki pages, team spaces, and technical documents.",
    );
    expect(
      await within(row).findByRole("link", { name: "Add another Confluence" }),
    ).toHaveAttribute("href", "/connectors/new/confluence");
    expect(within(row).getByText("Connected")).toBeInTheDocument();
  });

  it("lists only API providers, with no placeholder or 'Soon' entries", async () => {
    renderPage();
    await screen.findByText("Notion");
    expect(screen.queryByText(/^Soon$/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/notify me/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/coming soon/i)).not.toBeInTheDocument();
    expect(screen.queryByText("Slack")).not.toBeInTheDocument();
    expect(screen.queryByText("GitHub")).not.toBeInTheDocument();
    expect(screen.queryByText("GitLab")).not.toBeInTheDocument();
  });

  it("renders a generic card for a provider key without presentation metadata", async () => {
    mockApi.listProviders.mockResolvedValue({
      items: [makeProvider({ key: "acme_wiki", display_name: "Acme Wiki" })],
      total: 1,
    });
    mockApi.listConnectorConnections.mockResolvedValue(
      makeConnectionsResponse([]),
    );
    renderPage();

    const row = await catalogRow("Sync content from Acme Wiki into Rudix.");
    expect(within(row).getByText("A")).toBeInTheDocument();
    expect(
      within(row).getByRole("link", { name: "Connect Acme Wiki" }),
    ).toHaveAttribute("href", "/connectors/new/acme_wiki");
  });

  it("shows the empty state copy without Jira", async () => {
    mockApi.listConnectorConnections.mockResolvedValue(
      makeConnectionsResponse([]),
    );
    renderPage();
    expect(
      await screen.findByText(/You can also upload documents directly/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/jira/i)).not.toBeInTheDocument();
  });

  it("shows an empty catalog message when no providers are registered", async () => {
    mockApi.listProviders.mockResolvedValue({ items: [], total: 0 });
    renderPage();
    expect(
      await screen.findByText(
        "No connectors are available in this environment.",
      ),
    ).toBeInTheDocument();
  });

  it("shows a catalog error with retry when providers fail to load", async () => {
    mockApi.listProviders
      .mockRejectedValueOnce(new Error("down"))
      .mockResolvedValueOnce({
        items: [makeProvider({ key: "notion", display_name: "Notion" })],
        total: 1,
      });
    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByText("down")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText("Notion")).toBeInTheDocument();
  });
});
