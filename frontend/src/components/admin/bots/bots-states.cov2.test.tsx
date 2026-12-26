import { onlineManager } from "@tanstack/react-query";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminBotsPage } from "@/components/admin/bots/AdminBotsPage";
import { ChannelScopesEditor } from "@/components/admin/bots/ChannelScopesEditor";
import { DisconnectDialog } from "@/components/admin/bots/DisconnectDialog";
import { UserMappingsTable } from "@/components/admin/bots/UserMappingsTable";

import {
  DEFAULT_CONFIG,
  INSTALLATION,
  USAGE,
  apiError,
  renderWithClient,
  sessionFor,
} from "./testSupport";

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: sessionFor("owner"),
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));
vi.mock("@/components/admin/AdminBarChartsLazy", () => ({
  HorizontalBarChart: () => <div>chart</div>,
}));

const mocks = vi.hoisted(() => ({
  listBotInstallations: vi.fn(),
  getBotUsage: vi.fn(),
  getBotChannelScopes: vi.fn(),
  putBotChannelScopes: vi.fn(),
  listBotUserMappings: vi.fn(),
  upsertBotUserMapping: vi.fn(),
  listCollections: vi.fn(),
  listTeamMembers: vi.fn(),
}));

vi.mock("@/lib/api/bots", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/bots")>();
  return { ...actual, ...mocks };
});
vi.mock("@/lib/api/collections", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/collections")>();
  return { ...actual, listCollections: mocks.listCollections };
});
vi.mock("@/lib/api/team", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/team")>();
  return {
    ...actual,
    listTeamMembers: mocks.listTeamMembers,
    getTeamCapabilities: () => ({
      listMembersEnabled: false,
      inviteEnabled: false,
      updateRoleEnabled: false,
      removeMemberEnabled: false,
    }),
  };
});

const UUID = "11111111-1111-4111-8111-111111111111";

beforeEach(() => {
  vi.clearAllMocks();
  mocks.listBotUserMappings.mockResolvedValue({ items: [], total: 0 });
  mocks.listCollections.mockResolvedValue({
    items: [{ collection_id: "c1", name: "Policies" }],
    total: 1,
    limit: 20,
    offset: 0,
  });
});

describe("ChannelScopesEditor extra states", () => {
  it("adds a labelled channel and shows a known 422 save error", async () => {
    mocks.getBotChannelScopes.mockResolvedValue({ config: DEFAULT_CONFIG });
    mocks.putBotChannelScopes.mockRejectedValueOnce(
      apiError(422, { code: "unknown_document" }),
    );
    const user = userEvent.setup();
    renderWithClient(<ChannelScopesEditor installationId="inst-1" />);
    await user.type(await screen.findByLabelText("Channel ID"), "C9");
    await user.type(screen.getByLabelText("Label (optional)"), "Ops");
    await user.type(screen.getByLabelText(/^Document IDs/), UUID);
    await user.click(screen.getByRole("button", { name: "Add channel" }));
    expect(screen.getByText("Ops")).toBeInTheDocument();
    await user.click(
      screen.getByRole("button", { name: "Save channel settings" }),
    );
    expect(
      await screen.findByText(
        "A listed document does not belong to this organization.",
      ),
    ).toBeInTheDocument();
  });

  it("shows a saving label while the save is pending", async () => {
    mocks.getBotChannelScopes.mockResolvedValue({ config: DEFAULT_CONFIG });
    mocks.putBotChannelScopes.mockImplementationOnce(
      () => new Promise(() => {}),
    );
    const user = userEvent.setup();
    renderWithClient(<ChannelScopesEditor installationId="inst-1" />);
    await user.click(
      await screen.findByRole("checkbox", { name: "Specific documents" }),
    );
    await user.click(
      screen.getByRole("button", { name: "Save channel settings" }),
    );
    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("renders no editor while the query is paused offline", () => {
    onlineManager.setOnline(false);
    try {
      renderWithClient(<ChannelScopesEditor installationId="inst-1" />);
      expect(screen.queryByText("Loading channel sources…")).toBeNull();
      expect(screen.queryByLabelText("Channel ID")).toBeNull();
    } finally {
      onlineManager.setOnline(true);
    }
  });
});

describe("unlabelled installations and channels", () => {
  it("uses the workspace id in the disconnect title without a display name", async () => {
    const user = userEvent.setup();
    renderWithClient(
      <DisconnectDialog
        installation={{ ...INSTALLATION, display_name: null }}
      />,
    );
    await user.click(screen.getByRole("button", { name: "Disconnect" }));
    expect(screen.getByText("Disconnect T-1?")).toBeInTheDocument();
  });

  it("titles the selected installation by workspace id without a display name", async () => {
    mocks.listBotInstallations.mockResolvedValue({
      items: [{ ...INSTALLATION, display_name: null }],
      total: 1,
    });
    mocks.getBotChannelScopes.mockResolvedValue({ config: DEFAULT_CONFIG });
    mocks.getBotUsage.mockResolvedValue(USAGE);
    renderWithClient(<AdminBotsPage />);
    expect(
      await screen.findByRole("heading", { name: /T-1/ }),
    ).toBeInTheDocument();
  });

  it("stores a channel without a label as null", async () => {
    mocks.getBotChannelScopes.mockResolvedValue({ config: DEFAULT_CONFIG });
    mocks.putBotChannelScopes.mockResolvedValue({ config: DEFAULT_CONFIG });
    const user = userEvent.setup();
    renderWithClient(<ChannelScopesEditor installationId="inst-1" />);
    await user.type(await screen.findByLabelText("Channel ID"), "C5");
    await user.type(screen.getByLabelText(/^Document IDs/), UUID);
    await user.click(screen.getByRole("button", { name: "Add channel" }));
    await user.click(
      screen.getByRole("button", { name: "Save channel settings" }),
    );
    await waitFor(() =>
      expect(mocks.putBotChannelScopes).toHaveBeenCalledWith(
        "inst-1",
        expect.objectContaining({
          channel_scopes: [
            {
              channel_id: "C5",
              label: null,
              scope_label_id: null,
              collection_ids: [],
              document_ids: [UUID],
            },
          ],
        }),
      ),
    );
  });
});

describe("UserMappingsTable extra states", () => {
  it("shows a saving label while the mapping is pending", async () => {
    mocks.upsertBotUserMapping.mockImplementationOnce(
      () => new Promise(() => {}),
    );
    const user = userEvent.setup();
    renderWithClient(<UserMappingsTable installationId="inst-1" />);
    await screen.findByText("No people mapped yet");
    await user.type(screen.getByLabelText("Slack or Teams user ID"), "U-1");
    await user.type(screen.getByLabelText("Rudix user"), UUID);
    await user.click(screen.getByRole("button", { name: "Save person" }));
    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("falls back to the raw user id for unknown members", async () => {
    mocks.listBotUserMappings.mockResolvedValue({
      items: [
        {
          id: "map-1",
          installation_id: "inst-1",
          organization_id: "org-1",
          rudix_user_id: UUID,
          external_user_id: "U-X",
          external_email: null,
          status: "active",
          created_at: "2026-11-01T00:00:00Z",
          updated_at: "2026-11-01T00:00:00Z",
        },
      ],
      total: 1,
    });
    renderWithClient(<UserMappingsTable installationId="inst-1" />);
    expect(await screen.findByText(UUID)).toBeInTheDocument();
  });

  it("flags a missing Rudix user and an invalid email", async () => {
    const user = userEvent.setup();
    renderWithClient(<UserMappingsTable installationId="inst-1" />);
    await screen.findByText("No people mapped yet");
    await user.type(screen.getByLabelText("Slack or Teams user ID"), "U-1");
    await user.click(screen.getByRole("button", { name: "Save person" }));
    expect(
      await screen.findByText("Check the user ID, Rudix user, and email."),
    ).toBeInTheDocument();
    await user.type(screen.getByLabelText("Rudix user"), UUID);
    await user.type(screen.getByLabelText("Email (optional)"), "not-an-email");
    await user.click(screen.getByRole("button", { name: "Save person" }));
    expect(
      await screen.findByText("Check the user ID, Rudix user, and email."),
    ).toBeInTheDocument();
    expect(mocks.upsertBotUserMapping).not.toHaveBeenCalled();
  });
});
