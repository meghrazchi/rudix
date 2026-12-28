import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectorSetupPage } from "@/components/connectors/ConnectorSetupPage";
import type { ProviderSummary } from "@/lib/api/connector-providers";
import { normalizeApiError } from "@/lib/api/errors";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  getProvider: vi.fn(),
  connect: vi.fn(),
  reconnect: vi.fn(),
  list: vi.fn(),
  push: vi.fn(),
}));

vi.mock("@/lib/api/connector-providers", () => ({
  getProvider: api.getProvider,
}));
vi.mock("@/lib/api/connectors", () => ({
  connectWithKey: api.connect,
  reconnectWithKey: api.reconnect,
  listConnectorConnections: api.list,
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: api.push }) }));

const SECRET = "placeholder-secret";
const field = (name: string, changes = {}) => ({
  name,
  title: `Own ${name}`,
  help: null,
  secret: false,
  pattern: null,
  max_length: 40,
  ...changes,
});

function provider(changes: Partial<ProviderSummary> = {}): ProviderSummary {
  return {
    key: "demo",
    display_name: "Demo",
    enabled_by_default: true,
    has_oauth: false,
    is_prepared: true,
    connect_fields: [],
    app_console_url: "https://console.demo.test/keys",
    app_scopes: [],
    capabilities: {
      auth_type: "service_account",
      capabilities: [],
      rate_limits: [],
      export_formats: [],
      max_page_size: null,
      notes: null,
    },
    config_schema: {
      type: "object",
      properties: { prefix: { type: "string", title: "Folder" } },
    },
    sign_in: {
      fields: [
        field("secret", { secret: true, help: "Shown once." }),
        field("region", { pattern: "[a-z]+-[0-9]" }),
      ],
      settings: ["prefix"],
      instruction: "Create a key.",
      policy: '{\n  "read": true\n}',
      needs_secret: true,
    },
    ...changes,
  };
}

function failure(status: number, code: string, message = "From the server") {
  return normalizeApiError({
    status,
    payload: { error: { code, message }, detail: { code, message } },
  });
}

const secret = () => screen.findByLabelText(/Own secret/);
const region = () => screen.getByLabelText(/Own region/);

async function fill() {
  await userEvent.type(await secret(), ` ${SECRET} `);
  await userEvent.type(region(), "north-1");
}

describe("key sign-in", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getProvider.mockResolvedValue(provider());
    api.list.mockResolvedValue({ items: [], total: 0 });
    api.connect.mockResolvedValue({ id: "c1" });
    api.reconnect.mockResolvedValue({ id: "c1" });
  });

  it("asks for the declared fields and connects", async () => {
    renderWithProviders(<ConnectorSetupPage providerKey="demo" />);
    const input = await secret();
    expect(input).toHaveAttribute("type", "password");
    expect(input).toHaveAttribute("autocomplete", "off");
    expect(region()).toHaveAttribute("type", "text");
    expect(screen.getByText("Shown once.")).toBeInTheDocument();
    expect(screen.getByText(/Create a key\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Demo" })).toHaveAttribute(
      "href",
      "https://console.demo.test/keys",
    );
    expect(screen.queryByLabelText(/Connection name/)).toBeNull();
    const button = screen.getByRole("button", { name: "Connect" });
    expect(button).toBeDisabled();
    await fill();
    await userEvent.type(screen.getByLabelText(/Folder/), " hr ");
    await userEvent.click(button);
    await waitFor(() =>
      expect(api.push).toHaveBeenCalledWith("/connectors/c1"),
    );
    expect(api.connect).toHaveBeenCalledWith({
      provider_key: "demo",
      display_name: "Demo",
      credentials: { secret: SECRET, region: "north-1" },
      config: { prefix: "hr" },
    });
  });

  it("speaks of an address, not of a key, when nothing is secret", async () => {
    const signIn = provider().sign_in!;
    api.getProvider.mockResolvedValue(
      provider({
        app_console_url: null,
        sign_in: { ...signIn, fields: [field("region")], needs_secret: false },
      }),
    );
    renderWithProviders(<ConnectorSetupPage providerKey="demo" />);
    expect(
      await screen.findByText(/address is tried once/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/stored encrypted/)).toBeNull();
  });

  it("leaves out an empty setting and asks for a second name", async () => {
    api.list.mockResolvedValue({ items: [{ provider_key: "demo" }], total: 1 });
    renderWithProviders(<ConnectorSetupPage providerKey="demo" />);
    const name = await screen.findByLabelText(/Connection name/);
    await fill();
    await userEvent.clear(name);
    const button = screen.getByRole("button", { name: "Connect" });
    expect(button).toBeDisabled();
    await userEvent.type(name, "Second");
    await userEvent.click(button);
    await waitFor(() => expect(api.connect).toHaveBeenCalled());
    expect(api.connect.mock.calls[0][0]).toMatchObject({
      display_name: "Second",
      config: {},
    });
  });

  it("copies the policy", async () => {
    const user = userEvent.setup();
    const write = vi.spyOn(navigator.clipboard, "writeText");
    renderWithProviders(<ConnectorSetupPage providerKey="demo" />);
    await user.click(
      await screen.findByRole("button", { name: /Policy to copy/ }),
    );
    await user.click(screen.getByRole("button", { name: "Copy policy" }));
    expect(write).toHaveBeenCalledWith('{\n  "read": true\n}');
  });

  it("works without a policy and console, in our own words", async () => {
    const base = provider();
    api.getProvider.mockResolvedValue(
      provider({
        key: "amazon_s3",
        app_console_url: null,
        sign_in: { ...base.sign_in!, fields: [field("bucket")], policy: null },
      }),
    );
    renderWithProviders(<ConnectorSetupPage providerKey="amazon_s3" />);
    expect(await screen.findByLabelText(/^Bucket/)).toBeInTheDocument();
    expect(screen.getByText(/Create an IAM user/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /^Open/ })).toBeNull();
    expect(screen.queryByText("Policy to copy")).toBeNull();
  });

  it("says what is wrong with a value after leaving it", async () => {
    renderWithProviders(<ConnectorSetupPage providerKey="demo" />);
    await userEvent.click(await secret());
    expect(screen.queryByRole("alert")).toBeNull();
    await userEvent.type(region(), "North 1");
    await userEvent.tab();
    const [required, format] = screen.getAllByRole("alert");
    expect(required).toHaveTextContent("This field is required.");
    expect(format).toHaveTextContent(/does not look complete/);
    await userEvent.type(await secret(), "x".repeat(41));
    expect(screen.getAllByText(/does not look complete/)).toHaveLength(2);
  });

  it("gives a connection a new key and nothing else", async () => {
    api.list.mockResolvedValue({ items: [{ provider_key: "demo" }], total: 1 });
    renderWithProviders(
      <ConnectorSetupPage providerKey="demo" connectionId="c1" />,
    );
    await fill();
    expect(
      screen.getByRole("heading", { name: "New key for Demo" }),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText(/Folder|Connection name/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Save new key" }));
    await waitFor(() =>
      expect(api.push).toHaveBeenCalledWith("/connectors/c1"),
    );
    expect(api.reconnect).toHaveBeenCalledWith("c1", {
      credentials: { secret: SECRET, region: "north-1" },
    });
    expect(api.connect).not.toHaveBeenCalled();
  });

  it.each([
    [failure(422, "key_refused"), /refused the key/, true],
    [failure(422, "key_not_allowed"), /may not read/, true],
    [failure(502, "source_unavailable"), /did not answer/, false],
    [failure(429, "source_busy"), /source is busy/, false],
    [failure(403, "forbidden"), /do not have permission/, false],
    [failure(429, "rate_limited"), /Too many requests/, false],
    [new Error("Own words"), /Own words/, false],
  ])("shows %s and keeps the form", async (error, said, hasDetail) => {
    api.connect.mockRejectedValue(error);
    renderWithProviders(<ConnectorSetupPage providerKey="demo" />);
    await fill();
    await userEvent.click(screen.getByRole("button", { name: "Connect" }));
    expect(await screen.findByText(said)).toBeInTheDocument();
    expect(screen.queryByText("From the server") !== null).toBe(hasDetail);
    expect(screen.getByRole("button", { name: "Connect" })).toBeEnabled();
    expect(api.push).not.toHaveBeenCalled();
  });
});
