import { beforeEach, describe, expect, it, vi } from "vitest";

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { AdminBotsPage } from "@/components/admin/bots/AdminBotsPage";
import type { SessionState } from "@/lib/auth-session";

import {
  DEFAULT_CONFIG,
  INSTALLATION,
  USAGE,
  apiError,
  renderWithClient,
  sessionFor,
} from "./testSupport";

const mocks = vi.hoisted(() => ({
  authState: { status: "authenticated", session: null } as SessionState,
  listBotInstallations: vi.fn(),
  getBotChannelScopes: vi.fn(),
  putBotChannelScopes: vi.fn(),
  listBotUserMappings: vi.fn(),
  upsertBotUserMapping: vi.fn(),
  getBotUsage: vi.fn(),
  disconnectBotInstallation: vi.fn(),
  startSlackOAuth: vi.fn(),
  createBotInstallation: vi.fn(),
  updateBotCredential: vi.fn(),
  listCollections: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: mocks.authState,
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));

vi.mock("@/lib/api/bots", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/bots")>();
  return {
    ...actual,
    listBotInstallations: mocks.listBotInstallations,
    getBotChannelScopes: mocks.getBotChannelScopes,
    putBotChannelScopes: mocks.putBotChannelScopes,
    listBotUserMappings: mocks.listBotUserMappings,
    upsertBotUserMapping: mocks.upsertBotUserMapping,
    getBotUsage: mocks.getBotUsage,
    disconnectBotInstallation: mocks.disconnectBotInstallation,
    startSlackOAuth: mocks.startSlackOAuth,
    createBotInstallation: mocks.createBotInstallation,
    updateBotCredential: mocks.updateBotCredential,
  };
});

vi.mock("@/lib/api/collections", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/collections")>();
  return { ...actual, listCollections: mocks.listCollections };
});

vi.mock("@/lib/api/team", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/team")>();
  return {
    ...actual,
    getTeamCapabilities: () => ({
      listMembersEnabled: false,
      inviteEnabled: false,
      updateRoleEnabled: false,
      removeMemberEnabled: false,
    }),
  };
});

vi.mock("@/components/admin/AdminBarChartsLazy", () => ({
  HorizontalBarChart: ({
    data,
  }: {
    data: { label: string; value: number }[];
  }) => (
    <ul aria-label="usage chart">
      {data.map((d) => (
        <li key={d.label}>
          {d.label}: {d.value}
        </li>
      ))}
    </ul>
  ),
}));

const RUDIX_USER = "11111111-1111-4111-8111-111111111111";

beforeEach(() => {
  vi.clearAllMocks();
  mocks.authState = sessionFor("admin");
  mocks.listBotInstallations.mockResolvedValue({
    items: [INSTALLATION],
    total: 1,
  });
  mocks.getBotChannelScopes.mockResolvedValue({
    installation_id: "inst-1",
    config: DEFAULT_CONFIG,
  });
  mocks.listBotUserMappings.mockResolvedValue({ items: [], total: 0 });
  mocks.getBotUsage.mockResolvedValue(USAGE);
  mocks.listCollections.mockResolvedValue({
    items: [{ collection_id: "col-1", name: "HR handbook" }],
    total: 1,
    limit: 20,
    offset: 0,
  });
});

describe("AdminBotsPage access and states", () => {
  it("shows the forbidden state to a member without calling the API", () => {
    mocks.authState = sessionFor("member");
    renderWithClient(<AdminBotsPage />);
    expect(screen.getByText("Admins only")).toBeInTheDocument();
    expect(mocks.listBotInstallations).not.toHaveBeenCalled();
  });

  it("shows a loading state while installations load", () => {
    mocks.listBotInstallations.mockReturnValue(new Promise(() => {}));
    renderWithClient(<AdminBotsPage />);
    expect(screen.getByText("Loading bot installations…")).toBeInTheDocument();
  });

  it("shows the empty state when no bot is connected", async () => {
    mocks.listBotInstallations.mockResolvedValue({ items: [], total: 0 });
    renderWithClient(<AdminBotsPage />);
    expect(
      await screen.findByText("No bots connected yet"),
    ).toBeInTheDocument();
  });

  it("shows an error with retry", async () => {
    mocks.listBotInstallations
      .mockRejectedValueOnce(apiError(500))
      .mockResolvedValueOnce({ items: [], total: 0 });
    const user = userEvent.setup();
    renderWithClient(<AdminBotsPage />);
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    expect(
      await screen.findByText("No bots connected yet"),
    ).toBeInTheDocument();
  });

  it("shows forbidden when the API refuses the caller", async () => {
    mocks.listBotInstallations.mockRejectedValue(apiError(403));
    renderWithClient(<AdminBotsPage />);
    expect(await screen.findByText("Admins only")).toBeInTheDocument();
  });

  it("shows the retry-after time when rate limited", async () => {
    mocks.listBotInstallations.mockRejectedValue(
      apiError(429, { code: "rate_limit_exceeded", retry_after_seconds: 12 }),
    );
    renderWithClient(<AdminBotsPage />);
    expect(
      await screen.findByText("Too many requests. Try again in 12 seconds."),
    ).toBeInTheDocument();
  });

  it("shows a generic rate-limit message without retry-after", async () => {
    mocks.listBotInstallations.mockRejectedValue(apiError(429));
    renderWithClient(<AdminBotsPage />);
    expect(
      await screen.findByText(
        "Too many requests. Wait a moment, then try again.",
      ),
    ).toBeInTheDocument();
  });
});

describe("AdminBotsPage configuration", () => {
  it("redirects only to a Slack https URL", async () => {
    const navigate = vi.fn();
    mocks.startSlackOAuth
      .mockResolvedValueOnce({
        authorization_url: "https://evil.example.com/oauth",
        state: "s",
        redirect_uri: "r",
        scopes: [],
        expires_in_seconds: 600,
      })
      .mockResolvedValueOnce({
        authorization_url: "https://slack.com/oauth/v2/authorize?state=s",
        state: "s",
        redirect_uri: "r",
        scopes: [],
        expires_in_seconds: 600,
      });
    const user = userEvent.setup();
    renderWithClient(<AdminBotsPage navigate={navigate} />);

    await user.click(screen.getByRole("button", { name: "Connect Slack" }));
    expect(
      await screen.findByText(/sign-in link was not valid/),
    ).toBeInTheDocument();
    expect(navigate).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Connect Slack" }));
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith(
        "https://slack.com/oauth/v2/authorize?state=s",
      ),
    );
  });

  it("installs a Teams bot and never keeps the credential in the form", async () => {
    mocks.createBotInstallation.mockResolvedValue({
      ...INSTALLATION,
      id: "inst-2",
      provider: "teams",
    });
    mocks.updateBotCredential.mockResolvedValue(INSTALLATION.credential);
    const user = userEvent.setup();
    renderWithClient(<AdminBotsPage />);

    const form = screen.getByRole("form", { name: "Install the Teams bot" });
    await user.click(
      within(form).getByRole("button", { name: "Install Teams bot" }),
    );
    expect(await within(form).findAllByText("Required")).toHaveLength(2);

    await user.type(within(form).getByLabelText(/Bot or app ID/), "app-1");
    const secret = within(form).getByLabelText(/Bot credential/);
    await user.type(secret, "super-secret");
    await user.click(
      within(form).getByRole("button", { name: "Install Teams bot" }),
    );

    await waitFor(() =>
      expect(mocks.updateBotCredential).toHaveBeenCalledWith("inst-2", {
        bot_token: "super-secret",
        scopes: [],
      }),
    );
    expect(mocks.createBotInstallation).toHaveBeenCalledWith(
      expect.objectContaining({
        provider: "teams",
        external_workspace_id: "app-1",
      }),
    );
    await waitFor(() => expect(secret).toHaveValue(""));
    expect(await screen.findByText("Teams bot installed.")).toBeInTheDocument();
  });

  it("clears the credential after a failed install", async () => {
    mocks.createBotInstallation.mockRejectedValue(apiError(500));
    const user = userEvent.setup();
    renderWithClient(<AdminBotsPage />);
    const form = screen.getByRole("form", { name: "Install the Teams bot" });
    await user.type(within(form).getByLabelText(/Bot or app ID/), "app-1");
    const secret = within(form).getByLabelText(/Bot credential/);
    await user.type(secret, "super-secret");
    await user.click(
      within(form).getByRole("button", { name: "Install Teams bot" }),
    );
    await waitFor(() => expect(secret).toHaveValue(""));
  });

  it("maps a channel to a collection and saves allowed scopes", async () => {
    mocks.putBotChannelScopes.mockImplementation(
      async (_id: string, config: unknown) => ({
        installation_id: "inst-1",
        config,
      }),
    );
    const user = userEvent.setup();
    renderWithClient(<AdminBotsPage />);

    expect(
      await screen.findByText(
        "No channels mapped. Every channel uses the default sources.",
      ),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add channel" }));
    expect(screen.getByText("Enter a channel ID.")).toBeInTheDocument();

    await user.type(screen.getByLabelText("Channel ID"), "C-HR");
    await user.click(screen.getByRole("button", { name: "Add channel" }));
    expect(
      screen.getByText("Choose at least one collection or document."),
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText(/Document IDs/), "nope");
    await user.click(screen.getByRole("button", { name: "Add channel" }));
    expect(
      screen.getByText("One or more document IDs are not valid."),
    ).toBeInTheDocument();
    await user.clear(screen.getByLabelText(/Document IDs/));

    await user.click(
      await screen.findByRole("checkbox", { name: "HR handbook" }),
    );
    await user.type(screen.getByLabelText("Label (optional)"), "HR");
    await user.click(screen.getByRole("button", { name: "Add channel" }));
    expect(screen.getByText("HR")).toBeInTheDocument();

    await user.type(screen.getByLabelText("Channel ID"), "C-HR");
    await user.type(screen.getByLabelText(/Document IDs/), RUDIX_USER);
    await user.click(screen.getByRole("button", { name: "Add channel" }));
    expect(
      screen.getByText("That channel is already mapped."),
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole("checkbox", { name: "No document scope" }),
    );
    await user.click(
      screen.getByRole("checkbox", { name: "Only answer in mapped channels" }),
    );
    await user.click(
      screen.getByRole("button", { name: "Save channel settings" }),
    );

    await waitFor(() =>
      expect(mocks.putBotChannelScopes).toHaveBeenCalledWith("inst-1", {
        channel_scopes: [
          {
            channel_id: "C-HR",
            label: "HR",
            scope_label_id: null,
            collection_ids: ["col-1"],
            document_ids: [],
          },
        ],
        allowed_scope_modes: ["all", "collection", "documents"],
        require_channel_mapping: true,
      }),
    );
    expect(
      await screen.findByText("Channel settings saved."),
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Remove channel C-HR" }),
    );
    expect(
      screen.getByText(
        "No channels mapped. Every channel uses the default sources.",
      ),
    ).toBeInTheDocument();
  });

  it("keeps at least one scope mode and explains cross-org targets", async () => {
    mocks.getBotChannelScopes.mockResolvedValue({
      installation_id: "inst-1",
      config: { ...DEFAULT_CONFIG, allowed_scope_modes: ["collection"] },
    });
    mocks.putBotChannelScopes.mockRejectedValue(
      apiError(422, { code: "unknown_collection", ids: ["x"] }),
    );
    const user = userEvent.setup();
    renderWithClient(<AdminBotsPage />);

    const only = await screen.findByRole("checkbox", { name: "Collections" });
    expect(only).toBeDisabled();
    await user.click(
      screen.getByRole("checkbox", { name: "Specific documents" }),
    );
    await user.click(
      screen.getByRole("checkbox", { name: "Specific documents" }),
    );
    await user.click(
      screen.getByRole("checkbox", { name: "Specific documents" }),
    );
    await user.click(
      screen.getByRole("button", { name: "Save channel settings" }),
    );
    expect(
      await screen.findByText(
        "A selected collection does not belong to this organization.",
      ),
    ).toBeInTheDocument();
  });

  it("shows other channel-scope save errors through the shared error block", async () => {
    mocks.putBotChannelScopes.mockRejectedValue(apiError(500));
    const user = userEvent.setup();
    renderWithClient(<AdminBotsPage />);
    await user.click(
      await screen.findByRole("checkbox", { name: "No document scope" }),
    );
    await user.click(
      screen.getByRole("button", { name: "Save channel settings" }),
    );
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
  });
});
