import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectorSetupPage } from "@/components/connectors/ConnectorSetupPage";
import type { ProviderSummary } from "@/lib/api/connector-providers";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  getProvider: vi.fn(),
  connect: vi.fn(),
  create: vi.fn(),
  list: vi.fn(),
  push: vi.fn(),
}));

vi.mock("@/lib/api/connector-providers", () => ({
  getProvider: api.getProvider,
}));
vi.mock("@/lib/api/connectors", () => ({
  beginConnectorOAuthConnect: api.connect,
  createConnectorConnection: api.create,
  listConnectorConnections: api.list,
}));
vi.mock("@/lib/runtime-config", () => ({
  getFrontendRuntimeConfig: () => ({ apiUrl: "https://api.example.com/" }),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: api.push }) }));

function provider(changes: Partial<ProviderSummary> = {}): ProviderSummary {
  return {
    key: "demo",
    display_name: "Demo",
    enabled_by_default: true,
    has_oauth: true,
    is_prepared: true,
    connect_fields: [],
    app_console_url: "https://console.demo.test/apps",
    app_scopes: ["read"],
    capabilities: {
      auth_type: "oauth2",
      capabilities: [],
      rate_limits: [],
      export_formats: [],
      max_page_size: null,
      notes: null,
    },
    config_schema: {
      type: "object",
      properties: {
        site: { type: "string", title: "Demo address" },
        rooms: { type: "array", title: "Rooms" },
      },
    },
    ...changes,
  };
}

const signIn = () => screen.findByRole("button", { name: "Sign in to Demo" });

describe("ConnectorSetupPage", () => {
  const assign = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubGlobal("location", { ...window.location, assign });
    api.getProvider.mockResolvedValue(provider());
    api.list.mockResolvedValue({ items: [], total: 0 });
    api.connect.mockResolvedValue({ authorization_url: "https://demo/auth" });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("connects with one click and no question", async () => {
    renderWithProviders(<ConnectorSetupPage providerKey="demo" />);
    const button = await signIn();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Preparation for Demo/ }),
    ).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(button);
    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith("https://demo/auth"),
    );
    expect(api.connect).toHaveBeenCalledWith({
      provider_key: "demo",
      display_name: "Demo",
      external_account_id: null,
      config: {},
      redirect_uri: "https://api.example.com/connectors/oauth/callback",
    });
  });

  it("asks Google for the members of groups only on request", async () => {
    api.getProvider.mockResolvedValue(
      provider({ key: "google_drive", display_name: "Google Drive" }),
    );
    renderWithProviders(<ConnectorSetupPage providerKey="google_drive" />);
    const groups = await screen.findByRole("checkbox", {
      name: "Also read the members of Google groups",
    });
    expect(groups).not.toBeChecked();
    expect(groups).toHaveAccessibleDescription(/stay closed/);
    await userEvent.click(groups);
    await userEvent.click(
      screen.getByRole("button", { name: "Sign in to Google Drive" }),
    );
    await waitFor(() => expect(assign).toHaveBeenCalled());
    const scopes = "https://www.googleapis.com/auth";
    expect(api.connect.mock.calls[0][0].requested_scopes).toEqual([
      `${scopes}/drive.readonly`,
      `${scopes}/admin.directory.group.member.readonly`,
      `${scopes}/admin.directory.user.readonly`,
    ]);
  });

  it("lets anybody sign in to Microsoft and asks for groups on request", async () => {
    api.getProvider.mockResolvedValue(
      provider({
        key: "microsoft-sharepoint-onedrive",
        display_name: "SharePoint",
      }),
    );
    renderWithProviders(
      <ConnectorSetupPage providerKey="microsoft-sharepoint-onedrive" />,
    );
    const button = await screen.findByRole("button", {
      name: "Sign in to SharePoint",
    });
    const groups = screen.getByRole("checkbox", {
      name: "Also read the members of Microsoft 365 and security groups",
    });
    expect(groups).not.toBeChecked();
    expect(groups).toHaveAccessibleDescription(/stay closed.*administrator/);
    await userEvent.click(button);
    await waitFor(() => expect(assign).toHaveBeenCalled());
    expect(api.connect.mock.calls[0][0]).not.toHaveProperty("requested_scopes");
  });

  it("asks Microsoft for the members of groups when the box is ticked", async () => {
    api.getProvider.mockResolvedValue(
      provider({
        key: "microsoft-sharepoint-onedrive",
        display_name: "SharePoint",
      }),
    );
    renderWithProviders(
      <ConnectorSetupPage providerKey="microsoft-sharepoint-onedrive" />,
    );
    await userEvent.click(await screen.findByRole("checkbox"));
    await userEvent.click(
      screen.getByRole("button", { name: "Sign in to SharePoint" }),
    );
    await waitFor(() => expect(assign).toHaveBeenCalled());
    expect(api.connect.mock.calls[0][0].requested_scopes).toEqual([
      "offline_access",
      "Files.Read.All",
      "Sites.Read.All",
      "User.Read",
      "User.ReadBasic.All",
      "GroupMember.ReadBasic.All",
    ]);
  });

  it("asks for the address only when the sign-in needs it", async () => {
    api.getProvider.mockResolvedValue(provider({ connect_fields: ["site"] }));
    api.connect.mockRejectedValue(new Error("not a valid address"));
    renderWithProviders(<ConnectorSetupPage providerKey="demo" />);
    const button = await signIn();
    expect(button).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/Demo address/), " acme ");
    await userEvent.click(button);
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(api.connect.mock.calls[0][0].config).toEqual({ site: "acme" });
    expect(assign).not.toHaveBeenCalled();
  });

  it("starts with the usual choice of an address setting", async () => {
    const region = {
      type: "string" as const,
      enum: ["com", "eu"],
      default: "com",
    };
    api.getProvider.mockResolvedValue(
      provider({
        connect_fields: ["region"],
        config_schema: { type: "object", properties: { region } },
      }),
    );
    renderWithProviders(<ConnectorSetupPage providerKey="demo" />);
    await userEvent.click(await signIn());
    await waitFor(() =>
      expect(api.connect.mock.calls[0][0].config).toEqual({ region: "com" }),
    );
  });

  it("asks for a name when the source is connected already", async () => {
    api.list.mockResolvedValue({ items: [{ provider_key: "demo" }], total: 1 });
    renderWithProviders(<ConnectorSetupPage providerKey="demo" />);
    const name = await screen.findByLabelText(/Connection name/);
    await userEvent.clear(name);
    expect(await signIn()).toBeDisabled();
    await userEvent.type(name, "Second");
    await userEvent.click(await signIn());
    await waitFor(() =>
      expect(api.connect.mock.calls[0][0].display_name).toBe("Second"),
    );
  });

  it("opens the guide when the server is not prepared", async () => {
    api.getProvider.mockResolvedValue(
      provider({ key: "notion", is_prepared: false }),
    );
    renderWithProviders(<ConnectorSetupPage providerKey="notion" />);
    expect(await signIn()).toBeDisabled();
    expect(
      screen.getByText("One preparation step is missing"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Notion integration setup/ }),
    ).toHaveAttribute("aria-expanded", "true");
  });

  it("creates the connection when there is no sign-in page", async () => {
    const base = provider();
    api.getProvider.mockResolvedValue(
      provider({
        has_oauth: false,
        connect_fields: undefined,
        capabilities: { ...base.capabilities, auth_type: "none" },
      }),
    );
    api.create.mockResolvedValue({ id: "c1" });
    renderWithProviders(<ConnectorSetupPage providerKey="demo" />);
    await userEvent.click(await signIn());
    await waitFor(() =>
      expect(api.push).toHaveBeenCalledWith("/connectors/c1"),
    );
    expect(screen.queryByText(/Preparation for/)).not.toBeInTheDocument();
  });

  it("offers another try when the source cannot be loaded", async () => {
    api.getProvider.mockRejectedValueOnce(new Error("down"));
    renderWithProviders(<ConnectorSetupPage providerKey="demo" />);
    expect(
      await screen.findByRole("heading", {
        name: "This source could not be loaded",
      }),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /retry|again/i }));
    expect(await signIn()).toBeInTheDocument();
  });
});
