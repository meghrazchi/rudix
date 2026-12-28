import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { AdminMCPPage } from "@/components/admin/AdminMCPPage";
import { governance } from "@/components/admin/governance/testSupport";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  state: {} as unknown,
  may: true,
  policy: vi.fn(),
  update: vi.fn(),
  status: vi.fn(),
  tools: vi.fn(),
  events: vi.fn(),
  governance: vi.fn(),
  save: vi.fn(),
  collections: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: m.state }),
}));
vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ hasPermission: () => m.may }),
}));
vi.mock("@/lib/api/mcp", () => ({
  getMCPPolicy: () => m.policy(),
  updateMCPPolicy: (payload: unknown) => m.update(payload),
  getMCPStatus: () => m.status(),
  listMCPTools: () => m.tools(),
  listMCPAuditEvents: (params: unknown) => m.events(params),
}));
vi.mock("@/lib/api/admin-governance", async (load) => ({
  ...(await load<object>()),
  getGovernancePolicy: () => m.governance(),
  updateGovernancePolicy: (payload: unknown) => m.save(payload),
}));
vi.mock("@/lib/api/collections", () => ({
  listCollections: () => m.collections(),
}));

const policy = (over: Record<string, unknown> = {}) => ({
  organization_id: "o1",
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
  ...over,
});
const status = (over: Record<string, unknown> = {}) => ({
  feature_enabled: true,
  auth_required: true,
  transport: "streamable_http",
  server_name: "Rudix MCP",
  rate_limit_enabled: true,
  rate_limit_requests: 30,
  rate_limit_window_seconds: 60,
  http_host: "0.0.0.0",
  http_port: 8010,
  http_path: "/mcp",
  dependencies: {},
  failed_dependencies: [],
  ...over,
});
const server = (over: Record<string, unknown> = {}) => ({
  server_id: "team-tools",
  enabled: true,
  transport: "streamable_http",
  base_url: "https://tools.example.com/mcp",
  auth_type: "bearer",
  auth_header_name: null,
  auth_secret_ref: "TEAM_TOKEN",
  allow_tools: ["search"],
  read_only_tools: ["search"],
  side_effect_tools: [],
  required_roles: ["owner"],
  expose_on_mcp_surface: false,
  approval_required_for_side_effect: true,
  ...over,
});
const toggle = (name: string, index = 0) =>
  fireEvent.click(screen.getAllByRole("checkbox", { name })[index]);
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const dialog = () => within(screen.getByRole("dialog"));
const open = async () => {
  renderWithProviders(<AdminMCPPage />);
  await screen.findByText("Outside apps may connect");
  await screen.findByRole("switch");
};
const sent = async () => {
  await waitFor(() => expect(m.update).toHaveBeenCalled());
  return m.update.mock.lastCall?.[0];
};

beforeEach(() => {
  vi.clearAllMocks();
  m.may = true;
  m.state = { status: "authenticated", session: { role: "admin" } };
  m.policy.mockResolvedValue(policy());
  m.update.mockImplementation((change) => Promise.resolve(policy(change)));
  m.status.mockResolvedValue(status());
  m.tools.mockResolvedValue({ items: [], total: 0 });
  m.events.mockResolvedValue({ items: [], total: 0 });
  m.governance.mockResolvedValue(governance());
  m.save.mockResolvedValue({ policy: governance().policy, warnings: [] });
  m.collections.mockResolvedValue({
    items: [{ collection_id: "c1", name: "Contracts" }],
    total: 1,
  });
});

it("is closed without the permission and without the admin role", () => {
  m.may = false;
  m.state = { status: "authenticated", session: { role: "member" } };
  renderWithProviders(<AdminMCPPage />);
  expect(screen.getByText("You do not have access")).toBeInTheDocument();
  expect(m.policy).not.toHaveBeenCalled();
  expect(m.governance).not.toHaveBeenCalled();
});

it("shows each role only what the server allows it", async () => {
  m.state = { status: "authenticated", session: { role: "developer" } };
  const first = renderWithProviders(<AdminMCPPage />);
  await screen.findByText("Outside apps may connect");
  expect(m.governance).not.toHaveBeenCalled();
  first.unmount();

  m.may = false;
  m.state = { status: "authenticated", session: { role: "admin" } };
  m.policy.mockClear();
  renderWithProviders(<AdminMCPPage />);
  await screen.findByText("Outside tool servers");
  expect(m.policy).not.toHaveBeenCalled();
});

it("warns when MCP is off on the server or open to everybody", async () => {
  m.status.mockResolvedValue(
    status({
      feature_enabled: false,
      auth_required: false,
      rate_limit_enabled: false,
      failed_dependencies: ["mcp_sdk"],
    }),
  );
  await open();
  expect(await screen.findByText("FEATURE_ENABLE_MCP")).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent(/without a key/);
  expect(screen.getByText("Not working: mcp_sdk")).toBeInTheDocument();
  expect(screen.getByText("No key needed")).toBeInTheDocument();
});

it("explains how to connect an app", async () => {
  await open();
  expect(screen.getByText("http://<host>:8010/mcp")).toBeInTheDocument();
  expect(screen.getByText(/Bearer <your-api-key>/)).toBeInTheDocument();
  expect(screen.getByText("30 requests in 60 seconds")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Open API keys" })).toHaveAttribute(
    "href",
    "/admin/developers/api-keys",
  );
});

it("shows every part that did not load, and tries again", async () => {
  for (const load of [m.policy, m.status, m.tools, m.events, m.governance]) {
    load.mockRejectedValue(apiError(500, "down"));
  }
  renderWithProviders(<AdminMCPPage />);
  await waitFor(() => expect(screen.getAllByText("down")).toHaveLength(5));
  for (const button of screen.getAllByRole("button", { name: "Retry" })) {
    fireEvent.click(button);
  }
  await waitFor(() => {
    for (const load of [m.policy, m.status, m.tools, m.events, m.governance]) {
      expect(load).toHaveBeenCalledTimes(2);
    }
  });
});

it("saves the access without a question when nothing opens up", async () => {
  await open();
  toggle("Outside apps may connect");
  toggle("Every role may connect an app");
  toggle("Admin");
  press("Save changes");
  expect(await sent()).toEqual({
    enabled: true,
    read_only: true,
    redact_document_text: true,
    rate_limit_enabled: true,
    allowed_roles: ["owner"],
    allowed_resources: null,
    allowed_prompts: null,
    allowed_collections: null,
    capabilities_owner: null,
    capabilities_admin: null,
    capabilities_member: null,
    capabilities_viewer: null,
    rate_limit_requests: 30,
    rate_limit_window_seconds: 60,
    max_chunk_chars: null,
    max_request_bytes: null,
    max_response_bytes: null,
  });
  expect(await screen.findByText(/^Saved\./)).toBeInTheDocument();
});

it("says that without a role nobody can connect", async () => {
  m.policy.mockResolvedValue(policy({ allowed_roles: [] }));
  await open();
  expect(screen.getByText(/nobody can connect an app/)).toBeInTheDocument();
  toggle("Every role may connect an app");
  expect(screen.queryByText(/nobody can connect an app/)).toBeNull();
});

it("asks before apps lose the connection, may write or see texts", async () => {
  m.policy.mockResolvedValue(policy({ enabled: true, max_chunk_chars: 500 }));
  m.update.mockRejectedValueOnce(apiError(500, "try later"));
  await open();
  expect(
    screen.getByText("Apps see each passage only up to the length below."),
  ).toBeInTheDocument();
  toggle("Apps may only read");
  expect(screen.getByText(/^Apps may change things\./)).toBeInTheDocument();
  toggle("Protect the text of documents");
  expect(screen.getByRole("alert")).toHaveTextContent(/full text of documents/);
  toggle("Outside apps may connect");
  press("Save changes");
  expect(dialog().getAllByRole("listitem")).toHaveLength(3);
  expect(m.update).not.toHaveBeenCalled();
  press("I understand, save");
  expect(await dialog().findByText("try later")).toBeInTheDocument();
  press("Cancel");
  press("Save changes");
  press("I understand, save");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(await sent()).toMatchObject({
    enabled: false,
    read_only: false,
    redact_document_text: false,
    max_chunk_chars: 500,
  });
});

it("checks the numbers and can throw the changes away", async () => {
  await open();
  type("Requests", "");
  expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
  type("Requests", "10");
  type("Largest request (bytes)", "5");
  expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
  toggle("Limit how many requests an app can send");
  expect(screen.queryByLabelText("Requests")).toBeNull();
  press("Discard changes");
  expect(screen.getByLabelText("Requests")).toHaveValue(30);
});

it("shows a failed save", async () => {
  m.update.mockRejectedValue(apiError(422, "refused"));
  await open();
  toggle("Outside apps may connect");
  press("Save changes");
  expect(await screen.findByText("refused")).toBeInTheDocument();
});

it("limits what apps can reach", async () => {
  await open();
  toggle("All collections");
  toggle("All resources");
  toggle("All prompts");
  expect(screen.getAllByText(/^Nothing is chosen/)).toHaveLength(3);
  fireEvent.click(await screen.findByRole("checkbox", { name: "Contracts" }));
  expect(screen.getByText("1 collection chosen")).toBeInTheDocument();
  type("Allowed resources", "rag://documents/*\n\n rag://documents/* ");
  type("Allowed prompts", "summarize");
  expect(screen.queryByText(/^Nothing is chosen/)).toBeNull();
  press("Save changes");
  expect(await sent()).toMatchObject({
    allowed_collections: ["c1"],
    allowed_resources: ["rag://documents/*"],
    allowed_prompts: ["summarize"],
  });
});

it("shows saved limits and opens them again", async () => {
  m.policy.mockResolvedValue(
    policy({ allowed_resources: ["a", "b"], allowed_prompts: ["p"] }),
  );
  await open();
  expect(screen.getByLabelText("Allowed resources")).toHaveValue("a\nb");
  toggle("All resources");
  toggle("All prompts");
  press("Save changes");
  expect(await sent()).toMatchObject({
    allowed_resources: null,
    allowed_prompts: null,
  });
});

it("chooses what a role may do", async () => {
  m.policy.mockResolvedValue(
    policy({ capabilities_owner: ["chat.answer", "extra.read"] }),
  );
  await open();
  const others = screen.getByLabelText("Other permissions");
  expect(others).toHaveValue("extra.read");
  toggle("Read passages");
  toggle("Ask questions");
  fireEvent.blur(others, { target: { value: "More.Read, chat.answer, " } });
  toggle("Default of this server", 1);
  press("Save changes");
  expect(await sent()).toMatchObject({
    capabilities_owner: ["documents.chunks.read", "more.read"],
    capabilities_admin: [
      "documents.read",
      "documents.chunks.read",
      "documents.summary.read",
      "documents.compare.read",
      "pipeline.read",
    ],
    capabilities_member: null,
  });
});

it("says when a role can do nothing, and goes back to the default", async () => {
  m.policy.mockResolvedValue(policy({ capabilities_viewer: [] }));
  await open();
  expect(screen.getByText(/cannot use any tool/)).toBeInTheDocument();
  toggle("Default of this server", 3);
  press("Save changes");
  expect(await sent()).toMatchObject({ capabilities_viewer: null });
});

it("lists tools with old names last, and the latest activity", async () => {
  const tool = (public_name: string, deprecated_alias: boolean) => ({
    name: public_name,
    public_name,
    description: "Finds documents",
    capability: "documents.read",
    deprecated_alias,
  });
  m.tools.mockResolvedValue({
    items: [tool("old_search", true), tool("search", false)],
    total: 2,
  });
  m.events.mockResolvedValue({
    items: [
      {
        id: "e1",
        action: "mcp.policy.updated",
        user_id: "u1",
        resource_type: "mcp_policy",
        resource_id: null,
        metadata: { enabled: true },
        created_at: "2026-06-20T10:00:00Z",
      },
      {
        id: "e2",
        action: "mcp.other",
        user_id: null,
        resource_type: null,
        resource_id: null,
        metadata: {},
        created_at: "2026-06-20T10:00:00Z",
      },
    ],
    total: 2,
  });
  await open();
  const tools = await screen.findByRole("table", {
    name: "Tools apps can use",
  });
  const rows = within(tools).getAllByRole("row");
  expect(rows[1]).toHaveTextContent("Finds documents");
  expect(rows[2]).toHaveTextContent("Old name, still works");
  expect(m.events).toHaveBeenCalledWith({ limit: 50 });

  const buttons = screen.getAllByRole("button", { name: "Columns" });
  fireEvent.click(buttons[buttons.length - 1]);
  toggle("Person (ID)");
  expect(screen.getByText("u1")).toBeInTheDocument();
  fireEvent.click(screen.getByText("mcp.policy.updated"));
  expect(dialog().getByText(/"enabled": true/)).toBeInTheDocument();
  fireEvent.click(dialog().getByRole("button", { name: "Close" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("asks before agent tools are offered to outside apps", async () => {
  await open();
  fireEvent.click(screen.getByRole("switch"));
  press("Cancel");
  expect(m.save).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("switch"));
  press("Offer the tools");
  await waitFor(() =>
    expect(m.save).toHaveBeenCalledWith({
      mcp_exposure_enabled: true,
      side_effect_warning_acknowledged: false,
      cloud_fallback_warning_acknowledged: false,
    }),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("stops offering them at once and shows an error", async () => {
  m.governance.mockResolvedValue(governance({ mcp_exposure_enabled: true }));
  m.save.mockRejectedValue(apiError(500, "still on"));
  await open();
  fireEvent.click(screen.getByRole("switch"));
  expect(await screen.findByText("still on")).toBeInTheDocument();
  expect(m.save.mock.lastCall?.[0]).toMatchObject({
    mcp_exposure_enabled: false,
  });
});

it("adds an outside tool server after checking the form", async () => {
  await open();
  press("Add server");
  const add = () => dialog().getByRole("button", { name: "Add server" });
  expect(add()).toBeDisabled();
  type(/^Name/, "A");
  expect(dialog().getByText(/^Use small letters/)).toBeInTheDocument();
  type(/^Name/, "team");
  type(/^Address/, "ftp://x");
  expect(dialog().getByText(/^Enter an address/)).toBeInTheDocument();
  type(/^Address/, "https://team.example.com/mcp");
  expect(add()).toBeEnabled();
  type("Sign-in", "header");
  expect(add()).toBeDisabled();
  type(/^Header name/, "X-Key");
  type(/^Name of the secret/, "TEAM_KEY");
  type("Allowed tools", "search, search, write");
  type("Tools that only read", "search");
  type("Tools that change things", "search");
  expect(dialog().getAllByText("A tool cannot be in both lists.")).toHaveLength(
    2,
  );
  type("Tools that change things", "write");
  toggle("Admin");
  toggle("Owner");
  expect(dialog().getByText("Choose at least one role.")).toBeInTheDocument();
  toggle("Owner");
  toggle("Ask a person before a tool changes something");
  toggle("Use this server");
  toggle("Also offer its tools to outside apps");
  fireEvent.click(add());
  await waitFor(() =>
    expect(m.save.mock.lastCall?.[0]).toMatchObject({
      external_mcp_servers: [
        {
          server_id: "team",
          enabled: false,
          transport: "streamable_http",
          base_url: "https://team.example.com/mcp",
          auth_type: "header",
          auth_header_name: "X-Key",
          auth_secret_ref: "TEAM_KEY",
          allow_tools: ["search", "write"],
          read_only_tools: ["search"],
          side_effect_tools: ["write"],
          required_roles: ["owner"],
          expose_on_mcp_surface: true,
          approval_required_for_side_effect: false,
        },
      ],
    }),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("does not send a secret name that is not used", async () => {
  m.governance.mockResolvedValue(
    governance({ external_mcp_servers: [server()] } as never),
  );
  await open();
  await chooseRowAction("Edit", "team-tools");
  expect(screen.getByLabelText(/^Name/, { selector: ":disabled" })).toHaveValue(
    "team-tools",
  );
  type("Sign-in", "none");
  press("Save server");
  await waitFor(() =>
    expect(m.save.mock.lastCall?.[0]).toMatchObject({
      external_mcp_servers: [{ auth_type: "none", auth_secret_ref: null }],
    }),
  );
});

it("refuses a name that is taken", async () => {
  m.governance.mockResolvedValue(
    governance({ external_mcp_servers: [server()] } as never),
  );
  await open();
  press("Add server");
  type(/^Name/, "team-tools");
  expect(
    dialog().getByText("Another server has this name."),
  ).toBeInTheDocument();
  press("Cancel");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("removes a server after a question and keeps the others", async () => {
  m.governance.mockResolvedValue(
    governance(
      {
        external_mcp_servers: [
          server(),
          server({ server_id: "old", enabled: false, allow_tools: [] }),
        ],
      } as never,
      {
        mcp_status: {
          ...governance().mcp_status,
          feature_enable_external_mcp_connectors: false,
          configured_global_external_servers: 2,
        },
      },
    ),
  );
  m.save.mockRejectedValueOnce(apiError(500, "try later"));
  await open();
  expect(
    screen.getByText("FEATURE_ENABLE_EXTERNAL_MCP_CONNECTORS"),
  ).toBeInTheDocument();
  expect(screen.getByText(/^2 more servers are set/)).toBeInTheDocument();
  expect(screen.getByText("Off")).toBeInTheDocument();
  await chooseRowAction("Remove", "old");
  press("Cancel");
  await chooseRowAction("Remove", "old");
  fireEvent.click(dialog().getByRole("button", { name: "Remove" }));
  expect(await dialog().findByText("try later")).toBeInTheDocument();
  fireEvent.click(dialog().getByRole("button", { name: "Remove" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(m.save.mock.lastCall?.[0]).toMatchObject({
    external_mcp_servers: [{ server_id: "team-tools" }],
  });
});

it("says which settings are not applied yet", async () => {
  await open();
  const notes = () => screen.getAllByText(/does not apply it yet/).length;
  // Read only, speed limit, tools for outside apps, outside servers.
  expect(notes()).toBe(4);
  toggle("All collections");
  expect(notes()).toBe(5);
});
