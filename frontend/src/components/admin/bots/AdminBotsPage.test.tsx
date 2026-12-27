import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { AdminBotsPage } from "@/components/admin/bots/AdminBotsPage";
import {
  apiError as apiErrorWith,
  DEFAULT_CONFIG,
  INSTALLATION,
  USAGE,
} from "@/components/admin/bots/testSupport";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  state: {} as unknown,
  canList: true,
  bots: vi.fn(),
  create: vi.fn(),
  credential: vi.fn(),
  slack: vi.fn(),
  scopes: vi.fn(),
  saveScopes: vi.fn(),
  mappings: vi.fn(),
  saveMapping: vi.fn(),
  usage: vi.fn(),
  disconnect: vi.fn(),
  members: vi.fn(),
  people: vi.fn(),
  collections: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: m.state }),
}));
vi.mock("@/lib/api/bots", async (load) => ({
  ...(await load<object>()),
  listBotInstallations: () => m.bots(),
  createBotInstallation: (body: unknown) => m.create(body),
  updateBotCredential: (id: string, body: unknown) => m.credential(id, body),
  startSlackOAuth: () => m.slack(),
  getBotChannelScopes: (id: string) => m.scopes(id),
  putBotChannelScopes: (id: string, config: unknown) =>
    m.saveScopes(id, config),
  listBotUserMappings: (id: string) => m.mappings(id),
  upsertBotUserMapping: (id: string, body: unknown) => m.saveMapping(id, body),
  getBotUsage: (id: string, days: number) => m.usage(id, days),
  disconnectBotInstallation: (id: string) => m.disconnect(id),
}));
vi.mock("@/lib/api/team", () => ({
  getTeamCapabilities: () => ({ listMembersEnabled: m.canList }),
  listTeamMembers: () => m.members(),
}));
vi.mock("@/lib/api/access-debugger", () => ({
  searchOrgUsers: () => m.people(),
}));
vi.mock("@/lib/api/collections", () => ({
  listCollections: (params: unknown) => m.collections(params),
}));

const DOC = "5b0f8a52-3f3a-4a8f-9a0a-2b7e1d9c4e11";
const channel = (over: Record<string, unknown> = {}) => ({
  channel_id: "C-1",
  label: "HR",
  scope_label_id: "label-1",
  collection_ids: ["c1"],
  document_ids: [DOC],
  ...over,
});
const mapping = (over: Record<string, unknown> = {}) => ({
  id: "m1",
  installation_id: "inst-1",
  organization_id: "org-1",
  rudix_user_id: "u1",
  external_user_id: "U-1",
  external_email: "ada@example.com",
  status: "active",
  created_at: "2026-11-01T00:00:00Z",
  updated_at: "2026-11-01T00:00:00Z",
  ...over,
});
const config = (over: Record<string, unknown> = {}) =>
  m.scopes.mockResolvedValue({
    installation_id: "inst-1",
    config: { ...DEFAULT_CONFIG, ...over },
  });
const press = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const dialog = () => within(screen.getByRole("dialog"));
const box = (name: string) => screen.getByRole("checkbox", { name });
const openBot = async () => {
  renderWithProviders(<AdminBotsPage />);
  await chooseRowAction("Open settings", "Acme Slack");
  await screen.findByText("What the bot accepts");
};

beforeEach(() => {
  vi.clearAllMocks();
  m.canList = true;
  m.state = { status: "authenticated", session: { role: "admin" } };
  m.bots.mockResolvedValue({ items: [INSTALLATION], total: 1 });
  m.create.mockResolvedValue({ id: "inst-2" });
  m.credential.mockResolvedValue({});
  m.slack.mockResolvedValue({ authorization_url: "https://slack.com/oauth" });
  config();
  m.saveScopes.mockImplementation((id, next) =>
    Promise.resolve({ installation_id: id, config: next }),
  );
  m.mappings.mockResolvedValue({ items: [], total: 0 });
  m.saveMapping.mockResolvedValue(mapping());
  m.usage.mockResolvedValue(USAGE);
  m.disconnect.mockResolvedValue(INSTALLATION);
  m.members.mockResolvedValue({ items: [{ user_id: "u1", name: "Ada" }] });
  m.people.mockResolvedValue({
    items: [{ user_id: "u1", email: "ada@x.org", display_name: "Ada" }],
  });
  m.collections.mockResolvedValue({
    items: [{ collection_id: "c1", name: "Handbook" }],
    total: 1,
  });
});

it("is closed for people who are not admins", () => {
  m.state = { status: "authenticated", session: { role: "member" } };
  renderWithProviders(<AdminBotsPage />);
  expect(screen.getByText("You do not have access")).toBeInTheDocument();
  expect(m.bots).not.toHaveBeenCalled();
});

it("lists the bots with their state", async () => {
  const none = { ...INSTALLATION.credential, configured: false };
  m.bots.mockResolvedValue({
    items: [
      INSTALLATION,
      { ...INSTALLATION, id: "2", display_name: "Paused", status: "disabled" },
      {
        ...INSTALLATION,
        id: "3",
        display_name: null,
        external_workspace_id: "azure-1",
        provider: "teams",
        credential: none,
      },
      {
        ...INSTALLATION,
        id: "4",
        display_name: "Left",
        status: "disabled",
        credential: none,
      },
    ],
    total: 4,
  });
  renderWithProviders(<AdminBotsPage />);
  await screen.findByText("Paused");
  for (const text of [
    "On",
    "Off",
    "No password stored",
    "Disconnected",
    "Microsoft Teams",
  ]) {
    expect(screen.getByText(text)).toBeInTheDocument();
  }
  fireEvent.click(screen.getByText("Left"));
  expect(await screen.findByText("What the bot accepts")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Disconnect" })).toBeNull();
  press("All bots");
  expect(screen.getByText("Paused")).toBeInTheDocument();
});

it("shows a failed load and tries again, then the empty list", async () => {
  m.bots.mockRejectedValueOnce(apiError(500, "down"));
  m.bots.mockResolvedValue({ items: [], total: 0 });
  renderWithProviders(<AdminBotsPage />);
  await screen.findByText("down");
  press("Retry");
  expect(await screen.findByText("No bots connected yet")).toBeInTheDocument();
});

it("goes only to a Slack address", async () => {
  const navigate = vi.fn();
  renderWithProviders(<AdminBotsPage navigate={navigate} />);
  m.slack.mockResolvedValueOnce({ authorization_url: "https://evil.io/x" });
  press("Connect Slack");
  expect(await screen.findByText(/was not valid/)).toBeInTheDocument();
  expect(navigate).not.toHaveBeenCalled();
  m.slack.mockRejectedValueOnce(apiError(500, "no app"));
  press("Connect Slack");
  expect(await screen.findByText("no app")).toBeInTheDocument();
  press("Connect Slack");
  await waitFor(() =>
    expect(navigate).toHaveBeenCalledWith("https://slack.com/oauth"),
  );
});

it("opens Slack in the same window", async () => {
  const assign = vi.fn();
  vi.stubGlobal("location", { ...window.location, assign });
  renderWithProviders(<AdminBotsPage />);
  press("Connect Slack");
  await waitFor(() =>
    expect(assign).toHaveBeenCalledWith("https://slack.com/oauth"),
  );
  vi.unstubAllGlobals();
});

it("connects Teams and forgets the password after an error", async () => {
  m.credential.mockRejectedValueOnce(apiError(500, "try later"));
  renderWithProviders(<AdminBotsPage />);
  press("Connect Teams");
  const submit = () => dialog().getByRole("button", { name: "Connect" });
  expect(submit()).toBeDisabled();
  type(/^Bot ID/, " app-1 ");
  type(/^Bot password/, "s3cret");
  fireEvent.click(submit());
  expect(await screen.findByText("try later")).toBeInTheDocument();
  expect(screen.getByLabelText(/^Bot password/)).toHaveValue("");
  expect(m.bots).toHaveBeenCalledTimes(2);
  type(/^Bot password/, "again");
  type("Tenant ID", "tenant");
  type("Name", "Teams bot");
  fireEvent.click(submit());
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(m.create.mock.calls.map(([body]) => body)).toEqual([
    {
      provider: "teams",
      external_workspace_id: "app-1",
      external_tenant_id: null,
      display_name: null,
      status: "enabled",
    },
    {
      provider: "teams",
      external_workspace_id: "app-1",
      external_tenant_id: "tenant",
      display_name: "Teams bot",
      status: "enabled",
    },
  ]);
  expect(m.credential).toHaveBeenLastCalledWith("inst-2", {
    bot_token: "again",
    scopes: [],
  });
  press("Connect Teams");
  press("Cancel");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("disconnects after a question", async () => {
  m.disconnect.mockRejectedValueOnce(apiError(500, "try later"));
  renderWithProviders(<AdminBotsPage />);
  await chooseRowAction("Disconnect", "Acme Slack");
  expect(dialog().getByText(/stored password is deleted/)).toBeInTheDocument();
  press("Cancel");
  await chooseRowAction("Open settings", "Acme Slack");
  press("Disconnect");
  const confirm = () => dialog().getByRole("button", { name: "Disconnect" });
  fireEvent.click(confirm());
  expect(await dialog().findByText("try later")).toBeInTheDocument();
  fireEvent.click(confirm());
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(m.disconnect).toHaveBeenLastCalledWith("inst-1");
});

it("adds a channel and says what is missing", async () => {
  config({ channel_scopes: [channel()] });
  await openBot();
  press("Add channel");
  const add = () => dialog().getByRole("button", { name: "Add channel" });
  expect(dialog().getByText(/^Choose at least one/)).toBeInTheDocument();
  type(/^Channel ID/, "C-1");
  expect(dialog().getByText(/already in the list/)).toBeInTheDocument();
  type(/^Channel ID/, " C-2 ");
  type("Document IDs", "abc");
  expect(dialog().getByText(/not a document ID/)).toBeInTheDocument();
  expect(add()).toBeDisabled();
  type("Document IDs", `${DOC}, ${DOC}`);
  fireEvent.click(await screen.findByRole("checkbox", { name: "Handbook" }));
  expect(dialog().getByText("1 chosen")).toBeInTheDocument();
  fireEvent.click(add());
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(m.saveScopes.mock.lastCall).toEqual([
    "inst-1",
    {
      ...DEFAULT_CONFIG,
      channel_scopes: [
        channel(),
        {
          channel_id: "C-2",
          label: null,
          scope_label_id: null,
          collection_ids: ["c1"],
          document_ids: [DOC],
        },
      ],
    },
  ]);
  expect(await screen.findByText("C-2")).toBeInTheDocument();
});

it("changes one channel and leaves the others", async () => {
  config({
    channel_scopes: [channel(), channel({ channel_id: "C-9", label: null })],
  });
  m.saveScopes.mockRejectedValueOnce(
    apiErrorWith(422, { code: "unknown_collection" }),
  );
  await openBot();
  await chooseRowAction("Edit", "HR");
  expect(screen.getByLabelText(/^Channel ID/)).toBeDisabled();
  type("Name", "People team");
  fireEvent.click(await screen.findByRole("checkbox", { name: "Handbook" }));
  press("Save channel");
  expect(await screen.findByText(/no longer exists/)).toBeInTheDocument();
  press("Save channel");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(m.saveScopes.mock.lastCall?.[1].channel_scopes).toEqual([
    channel({ label: "People team", collection_ids: [] }),
    channel({ channel_id: "C-9", label: null }),
  ]);
  await chooseRowAction("Edit", "C-9");
  expect(dialog().getByText("C-9")).toBeInTheDocument();
  press("Cancel");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it.each([
  [false, /searches everything a person may see/, /In every channel/],
  [true, /stops answering in this channel/, /answers nowhere now/],
])(
  "removes a channel after a question (strict: %s)",
  async (strict, warning, after) => {
    config({ channel_scopes: [channel()], require_channel_mapping: strict });
    m.saveScopes.mockRejectedValueOnce(apiError(500, "try later"));
    await openBot();
    await chooseRowAction("Remove", "HR");
    expect(dialog().getByText(warning)).toBeInTheDocument();
    press("Cancel");
    await chooseRowAction("Remove", "HR");
    fireEvent.click(dialog().getByRole("button", { name: "Remove" }));
    expect(await dialog().findByText("try later")).toBeInTheDocument();
    fireEvent.click(dialog().getByRole("button", { name: "Remove" }));
    expect(await screen.findByText(after)).toBeInTheDocument();
  },
);

it("saves what the bot accepts and keeps one kind of question", async () => {
  await openBot();
  fireEvent.click(box("Answer only in the channels above"));
  for (const name of [
    "Chosen collections",
    "Chosen documents",
    "General questions without documents",
    "Everything they may see",
  ]) {
    fireEvent.click(box(name));
  }
  expect(screen.getByText("Choose at least one.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
  fireEvent.click(box("Chosen documents"));
  fireEvent.click(box("Everything they may see"));
  press("Save changes");
  expect(await screen.findByText(/^Saved\./)).toBeInTheDocument();
  expect(m.saveScopes.mock.lastCall?.[1]).toEqual({
    channel_scopes: [],
    allowed_scope_modes: ["all", "documents"],
    require_channel_mapping: true,
  });
  fireEvent.click(box("Chosen collections"));
  press("Discard changes");
  expect(box("Chosen collections")).not.toBeChecked();
});

it("connects a person and turns people off and on", async () => {
  m.mappings.mockResolvedValue({
    items: [
      mapping(),
      mapping({
        id: "m2",
        external_user_id: "U-2",
        external_email: null,
        rudix_user_id: "gone",
        status: "disabled",
      }),
    ],
    total: 2,
  });
  await openBot();
  expect(await screen.findByText("Ada")).toBeInTheDocument();
  expect(screen.getByText("gone")).toBeInTheDocument();
  press("Turn off");
  await waitFor(() =>
    expect(m.saveMapping.mock.lastCall?.[1]).toMatchObject({
      external_user_id: "U-1",
      status: "disabled",
    }),
  );
  m.saveMapping.mockRejectedValueOnce(apiError(500, "not now"));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Turn on" })).toBeEnabled(),
  );
  press("Turn on");
  expect(await screen.findByText("not now")).toBeInTheDocument();
  expect(m.saveMapping.mock.lastCall?.[1]).toMatchObject({ status: "active" });

  press("Add person");
  expect(screen.queryByText("not now")).toBeNull();
  const add = () => dialog().getByRole("button", { name: "Add person" });
  type(/^Slack or Teams ID/, " U-3 ");
  type("Email in Slack or Teams", "nonsense");
  expect(dialog().getByText(/valid email/)).toBeInTheDocument();
  type("Email in Slack or Teams", "");
  expect(add()).toBeDisabled();
  fireEvent.focus(dialog().getByRole("combobox"));
  fireEvent.mouseDown(await screen.findByRole("option", { name: /Ada/ }));
  fireEvent.click(add());
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(m.saveMapping.mock.lastCall).toEqual([
    "inst-1",
    {
      external_user_id: "U-3",
      rudix_user_id: "u1",
      external_email: null,
      status: "active",
    },
  ]);
  press("Add person");
  press("Cancel");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("shows account IDs when the member list is not available", async () => {
  m.canList = false;
  m.mappings.mockResolvedValue({ items: [mapping()], total: 1 });
  await openBot();
  expect(await screen.findByText("u1")).toBeInTheDocument();
  expect(m.members).not.toHaveBeenCalled();
});

it("shows the numbers of a period in words", async () => {
  await openBot();
  expect(await screen.findByText("Sources not allowed")).toBeInTheDocument();
  expect(screen.getByText("custom outcome")).toBeInTheDocument();
  m.usage.mockResolvedValue({ ...USAGE, totals: {} });
  type("Time", "7");
  expect(
    await screen.findByText("No questions in this time"),
  ).toBeInTheDocument();
  expect(m.usage).toHaveBeenLastCalledWith("inst-1", 7);
});

it("shows every part that did not load, and tries again", async () => {
  for (const load of [m.scopes, m.mappings, m.usage]) {
    load.mockRejectedValue(apiError(500, "down"));
  }
  renderWithProviders(<AdminBotsPage />);
  await chooseRowAction("Open settings", "Acme Slack");
  await waitFor(() => expect(screen.getAllByText("down")).toHaveLength(3));
  for (const button of screen.getAllByRole("button", { name: "Retry" })) {
    fireEvent.click(button);
  }
  await waitFor(() => {
    for (const load of [m.scopes, m.mappings, m.usage]) {
      expect(load).toHaveBeenCalledTimes(2);
    }
  });
});

it("searches the collections on the server", async () => {
  // The first failure is tried again by itself.
  m.collections.mockRejectedValueOnce(apiError(500, "down"));
  m.collections.mockRejectedValueOnce(apiError(500, "down"));
  m.collections.mockResolvedValue({ items: [], total: 0 });
  await openBot();
  press("Add channel");
  await dialog().findByText("down", {}, { timeout: 4000 });
  fireEvent.click(dialog().getByRole("button", { name: "Retry" }));
  await dialog().findByText("No collections found");
  fireEvent.change(dialog().getByRole("searchbox"), {
    target: { value: "hr" },
  });
  await waitFor(() =>
    expect(m.collections).toHaveBeenLastCalledWith({
      limit: 20,
      offset: 0,
      search: "hr",
    }),
  );
});
