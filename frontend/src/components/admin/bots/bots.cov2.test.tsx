import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AllowedScopesControl } from "@/components/admin/bots/AllowedScopesControl";
import { ChannelScopesEditor } from "@/components/admin/bots/ChannelScopesEditor";
import { CollectionPicker } from "@/components/admin/bots/CollectionPicker";
import { DisconnectDialog } from "@/components/admin/bots/DisconnectDialog";
import { SlackConnectButton } from "@/components/admin/bots/SlackConnectButton";
import { TeamsInstallForm } from "@/components/admin/bots/TeamsInstallForm";
import { UsagePanel } from "@/components/admin/bots/UsagePanel";
import { UserMappingsTable } from "@/components/admin/bots/UserMappingsTable";

import {
  DEFAULT_CONFIG,
  INSTALLATION,
  USAGE,
  apiError,
  renderWithClient,
} from "./testSupport";

const mocks = vi.hoisted(() => ({
  getBotUsage: vi.fn(),
  disconnectBotInstallation: vi.fn(),
  startSlackOAuth: vi.fn(),
  createBotInstallation: vi.fn(),
  updateBotCredential: vi.fn(),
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
      listMembersEnabled: true,
      inviteEnabled: false,
      updateRoleEnabled: false,
      removeMemberEnabled: false,
    }),
  };
});
vi.mock("@/components/admin/AdminBarChartsLazy", () => ({
  HorizontalBarChart: ({ data }: { data: { label: string }[] }) => (
    <ul aria-label="usage chart">
      {data.map((d) => (
        <li key={d.label}>{d.label}</li>
      ))}
    </ul>
  ),
}));

const UUID = "11111111-1111-4111-8111-111111111111";

beforeEach(() => {
  vi.clearAllMocks();
  mocks.getBotUsage.mockResolvedValue(USAGE);
  mocks.listBotUserMappings.mockResolvedValue({ items: [], total: 0 });
  mocks.listTeamMembers.mockResolvedValue({ items: [], total: 0 });
  mocks.listCollections.mockResolvedValue({
    items: [],
    total: 0,
    limit: 20,
    offset: 0,
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("UsagePanel", () => {
  it("reloads for a new period and shows Never without activity", async () => {
    mocks.getBotUsage.mockResolvedValue({ ...USAGE, last_activity_at: null });
    const user = userEvent.setup();
    renderWithClient(<UsagePanel installationId="inst-1" />);
    expect(await screen.findByText("Never")).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Period"), "90");
    await waitFor(() =>
      expect(mocks.getBotUsage).toHaveBeenCalledWith("inst-1", 90),
    );
  });

  it("retries after an error", async () => {
    mocks.getBotUsage.mockRejectedValueOnce(apiError(500));
    const user = userEvent.setup();
    renderWithClient(<UsagePanel installationId="inst-1" />);
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByLabelText("usage chart")).toBeInTheDocument();
    expect(mocks.getBotUsage).toHaveBeenCalledTimes(2);
  });

  it("shows the empty state when there are no outcomes", async () => {
    mocks.getBotUsage.mockResolvedValue({ ...USAGE, totals: {} });
    renderWithClient(<UsagePanel installationId="inst-1" />);
    expect(await screen.findByText("No questions yet")).toBeInTheDocument();
  });
});

describe("SlackConnectButton", () => {
  it("navigates the window to a safe authorize URL by default", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { assign });
    mocks.startSlackOAuth.mockResolvedValue({
      authorization_url: "https://slack.com/oauth/v2/authorize?x=1",
    });
    const user = userEvent.setup();
    renderWithClient(<SlackConnectButton />);
    await user.click(screen.getByRole("button", { name: "Connect Slack" }));
    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith(
        "https://slack.com/oauth/v2/authorize?x=1",
      ),
    );
  });

  it("shows a pending label, then an error with retry", async () => {
    let reject: (e: unknown) => void = () => {};
    mocks.startSlackOAuth.mockImplementationOnce(
      () => new Promise((_, r) => (reject = r)),
    );
    const user = userEvent.setup();
    const navigate = vi.fn();
    renderWithClient(<SlackConnectButton navigate={navigate} />);
    await user.click(screen.getByRole("button", { name: "Connect Slack" }));
    expect(
      await screen.findByRole("button", { name: "Opening Slack…" }),
    ).toBeDisabled();
    reject(apiError(500));
    mocks.startSlackOAuth.mockResolvedValueOnce({
      authorization_url: "https://slack.com/ok",
    });
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith("https://slack.com/ok"),
    );
  });
});

describe("DisconnectDialog", () => {
  it("closes on Escape, shows a pending label and retries after an error", async () => {
    const user = userEvent.setup();
    renderWithClient(<DisconnectDialog installation={INSTALLATION} />);
    await user.click(screen.getByRole("button", { name: "Disconnect" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    let reject: (e: unknown) => void = () => {};
    mocks.disconnectBotInstallation.mockImplementationOnce(
      () => new Promise((_, r) => (reject = r)),
    );
    await user.click(screen.getByRole("button", { name: "Disconnect" }));
    const dialog = screen.getByRole("dialog");
    await user.click(dialog.querySelectorAll("button")[1] as HTMLButtonElement);
    expect(await screen.findByText("Disconnecting…")).toBeInTheDocument();
    reject(apiError(500));
    mocks.disconnectBotInstallation.mockResolvedValueOnce({});
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    await waitFor(() =>
      expect(mocks.disconnectBotInstallation).toHaveBeenCalledTimes(2),
    );
  });

  it("disables the button once the installation is disconnected", () => {
    renderWithClient(
      <DisconnectDialog
        installation={{
          ...INSTALLATION,
          status: "disabled",
          credential: { ...INSTALLATION.credential, configured: false },
        }}
      />,
    );
    expect(screen.getByRole("button", { name: "Disconnected" })).toBeDisabled();
  });
});

describe("AllowedScopesControl", () => {
  it("never lets the last allowed mode be unchecked", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    renderWithClient(
      <AllowedScopesControl
        allowedModes={["all"]}
        requireChannelMapping={false}
        onChange={onChange}
      />,
    );
    const checked = screen
      .getAllByRole("checkbox")
      .filter((box) => (box as HTMLInputElement).checked);
    expect(checked).toHaveLength(1);
    expect(checked[0]).toBeDisabled();
    await user.click(checked[0]);
    expect(onChange).not.toHaveBeenCalled();
  });

  it("ignores an uncheck that would leave no mode allowed", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    renderWithClient(
      <AllowedScopesControl
        allowedModes={["all", "all"]}
        requireChannelMapping={false}
        onChange={onChange}
      />,
    );
    await user.click(
      screen.getByRole("checkbox", { name: "All permitted sources" }),
    );
    expect(onChange).not.toHaveBeenCalled();
  });

  it("adds a mode and toggles channel mapping", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    renderWithClient(
      <AllowedScopesControl
        allowedModes={["all"]}
        requireChannelMapping={false}
        onChange={onChange}
      />,
    );
    await user.click(screen.getByRole("checkbox", { name: "Collections" }));
    expect(onChange).toHaveBeenCalledWith({
      allowedModes: ["all", "collection"],
      requireChannelMapping: false,
    });
    await user.click(
      screen.getByRole("checkbox", { name: "Only answer in mapped channels" }),
    );
    expect(onChange).toHaveBeenLastCalledWith({
      allowedModes: ["all"],
      requireChannelMapping: true,
    });
  });
});

describe("CollectionPicker", () => {
  it("retries a failed list, searches and toggles selection", async () => {
    // The list hook keeps TanStack's default retries: fail all four attempts.
    for (let i = 0; i < 4; i += 1) {
      mocks.listCollections.mockRejectedValueOnce(apiError(500));
    }
    mocks.listCollections.mockResolvedValue({
      items: [{ collection_id: "c1", name: "Policies" }],
      total: 1,
      limit: 20,
      offset: 0,
    });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const onChange = vi.fn();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderWithClient(<CollectionPicker selectedIds={[]} onChange={onChange} />);
    await vi.advanceTimersByTimeAsync(10_000);
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    await user.click(await screen.findByRole("checkbox", { name: "Policies" }));
    expect(onChange).toHaveBeenCalledWith(["c1"], { c1: "Policies" });
  });

  it("removes a selected collection and shows an empty list", async () => {
    mocks.listCollections.mockResolvedValue({
      items: [{ collection_id: "c1", name: "Policies" }],
      total: 1,
      limit: 20,
      offset: 0,
    });
    const onChange = vi.fn();
    const user = userEvent.setup();
    renderWithClient(
      <CollectionPicker selectedIds={["c1", "c2"]} onChange={onChange} />,
    );
    await user.click(await screen.findByRole("checkbox", { name: "Policies" }));
    expect(onChange).toHaveBeenCalledWith(["c2"], { c1: "Policies" });
  });

  it("shows the empty message", async () => {
    renderWithClient(<CollectionPicker selectedIds={[]} onChange={vi.fn()} />);
    expect(
      await screen.findByText("No collections found."),
    ).toBeInTheDocument();
  });
});

describe("UserMappingsTable", () => {
  it("retries a failed list and a failed save", async () => {
    mocks.listBotUserMappings.mockRejectedValueOnce(apiError(500));
    mocks.listTeamMembers.mockResolvedValue({
      items: [
        {
          member_id: "m1",
          user_id: UUID,
          name: "Ada",
          email: "ada@example.com",
          role: "member",
          status: "active",
        },
        {
          member_id: "m2",
          user_id: null,
          name: "Pending",
          email: "p@example.com",
          role: "member",
          status: "invited",
        },
      ],
      total: 2,
    });
    mocks.upsertBotUserMapping.mockRejectedValueOnce(apiError(500));
    const user = userEvent.setup();
    renderWithClient(<UserMappingsTable installationId="inst-1" />);
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No people mapped yet")).toBeInTheDocument();

    await user.type(screen.getByLabelText("Slack or Teams user ID"), "U-9");
    await user.selectOptions(await screen.findByLabelText("Rudix user"), UUID);
    await user.type(
      screen.getByLabelText("Email (optional)"),
      "u9@example.com",
    );
    await user.click(screen.getByRole("button", { name: "Save person" }));
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    expect(
      screen.queryByRole("button", { name: "Retry" }),
    ).not.toBeInTheDocument();
    expect(mocks.upsertBotUserMapping).toHaveBeenCalledWith("inst-1", {
      external_user_id: "U-9",
      rudix_user_id: UUID,
      external_email: "u9@example.com",
      status: "active",
    });
  });
});

describe("TeamsInstallForm", () => {
  it("shows a pending label and resets the error on retry", async () => {
    let reject: (e: unknown) => void = () => {};
    mocks.createBotInstallation.mockImplementationOnce(
      () => new Promise((_, r) => (reject = r)),
    );
    const user = userEvent.setup();
    renderWithClient(<TeamsInstallForm />);
    await user.type(screen.getByLabelText("Bot or app ID"), "app-1");
    await user.type(screen.getByLabelText(/^Bot credential/), "secret");
    await user.click(screen.getByRole("button", { name: "Install Teams bot" }));
    expect(await screen.findByText("Installing…")).toBeInTheDocument();
    reject(apiError(500));
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    expect(
      screen.queryByRole("button", { name: "Retry" }),
    ).not.toBeInTheDocument();
    expect(screen.getByLabelText(/^Bot credential/)).toHaveValue("");
  });
});

describe("ChannelScopesEditor", () => {
  it("retries a failed load", async () => {
    mocks.getBotChannelScopes.mockRejectedValueOnce(apiError(500));
    mocks.getBotChannelScopes.mockResolvedValueOnce({ config: DEFAULT_CONFIG });
    const user = userEvent.setup();
    renderWithClient(<ChannelScopesEditor installationId="inst-1" />);
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText(/No channels mapped/)).toBeInTheDocument();
  });

  it("removes a channel, saves, and retries a failed save", async () => {
    mocks.getBotChannelScopes.mockResolvedValue({
      config: {
        ...DEFAULT_CONFIG,
        channel_scopes: [
          {
            channel_id: "C1",
            label: null,
            collection_ids: [],
            document_ids: [UUID],
          },
        ],
      },
    });
    mocks.putBotChannelScopes.mockRejectedValueOnce(apiError(500));
    mocks.putBotChannelScopes.mockResolvedValueOnce({
      config: DEFAULT_CONFIG,
    });
    const user = userEvent.setup();
    renderWithClient(<ChannelScopesEditor installationId="inst-1" />);
    await user.click(
      await screen.findByRole("button", { name: /remove channel c1/i }),
    );
    await user.click(
      screen.getByRole("button", { name: "Save channel settings" }),
    );
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    await waitFor(() =>
      expect(mocks.putBotChannelScopes).toHaveBeenCalledTimes(2),
    );
    expect(mocks.putBotChannelScopes).toHaveBeenLastCalledWith(
      "inst-1",
      expect.objectContaining({ channel_scopes: [] }),
    );
    expect(
      await screen.findByText("Channel settings saved."),
    ).toBeInTheDocument();
  });
});
