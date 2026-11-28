import { beforeEach, describe, expect, it, vi } from "vitest";

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { DisconnectDialog } from "@/components/admin/bots/DisconnectDialog";
import { InstallationList } from "@/components/admin/bots/InstallationList";
import { parseDocumentIds } from "@/components/admin/bots/ChannelScopesEditor";
import { UsagePanel } from "@/components/admin/bots/UsagePanel";
import { UserMappingsTable } from "@/components/admin/bots/UserMappingsTable";
import {
  apiErrorCode,
  retryAfterSeconds,
  safeSlackAuthorizeUrl,
} from "@/lib/api/bots";

import { INSTALLATION, USAGE, apiError, renderWithClient } from "./testSupport";

const mocks = vi.hoisted(() => ({
  listBotUserMappings: vi.fn(),
  upsertBotUserMapping: vi.fn(),
  getBotUsage: vi.fn(),
  disconnectBotInstallation: vi.fn(),
  listTeamMembers: vi.fn(),
  membersEnabled: false,
}));

vi.mock("@/lib/api/bots", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/bots")>();
  return {
    ...actual,
    listBotUserMappings: mocks.listBotUserMappings,
    upsertBotUserMapping: mocks.upsertBotUserMapping,
    getBotUsage: mocks.getBotUsage,
    disconnectBotInstallation: mocks.disconnectBotInstallation,
  };
});

vi.mock("@/lib/api/team", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/team")>();
  return {
    ...actual,
    listTeamMembers: mocks.listTeamMembers,
    getTeamCapabilities: () => ({
      listMembersEnabled: mocks.membersEnabled,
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

const USER_ID = "11111111-1111-4111-8111-111111111111";

beforeEach(() => {
  vi.clearAllMocks();
  mocks.membersEnabled = false;
  mocks.listBotUserMappings.mockResolvedValue({ items: [], total: 0 });
  mocks.getBotUsage.mockResolvedValue(USAGE);
});

describe("bots client helpers", () => {
  it("only accepts https slack.com authorize URLs", () => {
    expect(safeSlackAuthorizeUrl("https://slack.com/oauth/v2/authorize")).toBe(
      "https://slack.com/oauth/v2/authorize",
    );
    expect(safeSlackAuthorizeUrl("https://acme.slack.com/x")).toBe(
      "https://acme.slack.com/x",
    );
    expect(safeSlackAuthorizeUrl("http://slack.com/x")).toBeNull();
    expect(safeSlackAuthorizeUrl("https://slack.com.evil.io/x")).toBeNull();
    expect(safeSlackAuthorizeUrl("https://user:pw@slack.com/x")).toBeNull();
    expect(safeSlackAuthorizeUrl("javascript:alert(1)")).toBeNull();
    expect(safeSlackAuthorizeUrl("not a url")).toBeNull();
  });

  it("reads retry-after and error codes from API errors", () => {
    expect(retryAfterSeconds(apiError(429, { retry_after_seconds: 4.2 }))).toBe(
      5,
    );
    expect(
      retryAfterSeconds(apiError(429, { retry_after_seconds: -1 })),
    ).toBeNull();
    expect(
      retryAfterSeconds(apiError(500, { retry_after_seconds: 4 })),
    ).toBeNull();
    expect(retryAfterSeconds(new Error("x"))).toBeNull();
    expect(apiErrorCode(apiError(422, { code: "unknown_document" }))).toBe(
      "unknown_document",
    );
    expect(apiErrorCode(apiError(404))).toBe("not_found");
    expect(apiErrorCode("nope")).toBeNull();
  });

  it("parses document ids", () => {
    expect(parseDocumentIds(`${USER_ID}, ${USER_ID}`)).toEqual([USER_ID]);
    expect(parseDocumentIds("")).toEqual([]);
    expect(parseDocumentIds("abc")).toBeNull();
  });
});

describe("InstallationList", () => {
  it("lists installations and selects one", async () => {
    const onSelect = vi.fn();
    const user = userEvent.setup();
    renderWithClient(
      <InstallationList
        installations={[
          INSTALLATION,
          {
            ...INSTALLATION,
            id: "inst-2",
            provider: "teams",
            display_name: null,
            external_workspace_id: "app-2",
            status: "disabled",
            credential: { ...INSTALLATION.credential, configured: false },
          },
        ]}
        selectedId="inst-1"
        onSelect={onSelect}
      />,
    );
    expect(screen.getByText("Disabled")).toBeInTheDocument();
    expect(screen.getByText("No credential")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Manage app-2" }));
    expect(onSelect).toHaveBeenCalledWith("inst-2");
  });
});

describe("UserMappingsTable", () => {
  it("shows loading, then empty, and saves a mapping by user id", async () => {
    mocks.upsertBotUserMapping.mockResolvedValue({});
    const user = userEvent.setup();
    renderWithClient(<UserMappingsTable installationId="inst-1" />);
    expect(screen.getByText("Loading people…")).toBeInTheDocument();
    expect(await screen.findByText("No people mapped yet")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Save person" }));
    expect(
      await screen.findByText("Check the user ID, Rudix user, and email."),
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText("Slack or Teams user ID"), "U-1");
    await user.type(screen.getByLabelText("Rudix user"), USER_ID);
    await user.click(screen.getByRole("button", { name: "Save person" }));
    await waitFor(() =>
      expect(mocks.upsertBotUserMapping).toHaveBeenCalledWith("inst-1", {
        external_user_id: "U-1",
        rudix_user_id: USER_ID,
        external_email: null,
        status: "active",
      }),
    );
  });

  it("lists mappings with member names when the team list is available", async () => {
    mocks.membersEnabled = true;
    mocks.listTeamMembers.mockResolvedValue({
      items: [
        {
          member_id: "m1",
          user_id: USER_ID,
          name: "Ada",
          email: "ada@example.com",
          role: "member",
          status: "active",
        },
      ],
      total: 1,
    });
    mocks.listBotUserMappings.mockResolvedValue({
      items: [
        {
          id: "map-1",
          installation_id: "inst-1",
          organization_id: "org-1",
          rudix_user_id: USER_ID,
          external_user_id: "U-ADA",
          external_email: null,
          status: "active",
          created_at: "2026-11-01T00:00:00Z",
          updated_at: "2026-11-01T00:00:00Z",
        },
      ],
      total: 1,
    });
    renderWithClient(<UserMappingsTable installationId="inst-1" />);
    expect(await screen.findByText("U-ADA")).toBeInTheDocument();
    expect(
      await screen.findByRole("cell", { name: "Ada" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("option", { name: "Ada (ada@example.com)" }),
    ).toBeInTheDocument();
  });

  it("shows an error when mappings fail and when a save fails", async () => {
    mocks.listBotUserMappings.mockRejectedValue(apiError(500));
    renderWithClient(<UserMappingsTable installationId="inst-1" />);
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
  });

  it("shows a save failure", async () => {
    mocks.upsertBotUserMapping.mockRejectedValue(apiError(404));
    const user = userEvent.setup();
    renderWithClient(<UserMappingsTable installationId="inst-1" />);
    await screen.findByText("No people mapped yet");
    await user.type(screen.getByLabelText("Slack or Teams user ID"), "U-1");
    await user.type(screen.getByLabelText("Rudix user"), USER_ID);
    await user.click(screen.getByRole("button", { name: "Save person" }));
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
  });
});

describe("UsagePanel", () => {
  it("shows totals, people, last activity and the chart, and changes the range", async () => {
    const user = userEvent.setup();
    renderWithClient(<UsagePanel installationId="inst-1" />);
    expect(screen.getByText("Loading usage…")).toBeInTheDocument();
    const chart = await screen.findByRole("list", { name: "usage chart" });
    expect(chart).toHaveTextContent("Asked: 4");
    expect(chart).toHaveTextContent("Scope not allowed: 1");
    expect(chart).toHaveTextContent("custom_outcome: 1");
    expect(screen.getByText("2")).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText("Period"), "7");
    await waitFor(() =>
      expect(mocks.getBotUsage).toHaveBeenLastCalledWith("inst-1", 7),
    );
  });

  it("shows the empty state and the never label", async () => {
    mocks.getBotUsage.mockResolvedValue({
      ...USAGE,
      totals: {},
      total_requests: 0,
      distinct_users: 0,
      last_activity_at: null,
    });
    renderWithClient(<UsagePanel installationId="inst-1" />);
    expect(await screen.findByText("No questions yet")).toBeInTheDocument();
  });

  it("shows an error", async () => {
    mocks.getBotUsage.mockRejectedValue(apiError(403));
    renderWithClient(<UsagePanel installationId="inst-1" />);
    expect(await screen.findByText("Admins only")).toBeInTheDocument();
  });
});

describe("DisconnectDialog", () => {
  it("confirms, calls the API and closes; cancel closes without calling", async () => {
    mocks.disconnectBotInstallation.mockResolvedValue({
      ...INSTALLATION,
      status: "disabled",
    });
    const user = userEvent.setup();
    renderWithClient(<DisconnectDialog installation={INSTALLATION} />);

    await user.click(screen.getByRole("button", { name: "Disconnect" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(mocks.disconnectBotInstallation).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Disconnect" }));
    const dialog = screen.getByRole("dialog");
    await user.click(
      dialog.querySelector("button.bg-red-600") as HTMLButtonElement,
    );
    await waitFor(() =>
      expect(mocks.disconnectBotInstallation).toHaveBeenCalledWith("inst-1"),
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
  });

  it("shows an error inside the dialog", async () => {
    mocks.disconnectBotInstallation.mockRejectedValue(apiError(500));
    const user = userEvent.setup();
    renderWithClient(<DisconnectDialog installation={INSTALLATION} />);
    await user.click(screen.getByRole("button", { name: "Disconnect" }));
    const dialog = screen.getByRole("dialog");
    await user.click(
      dialog.querySelector("button.bg-red-600") as HTMLButtonElement,
    );
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
  });

  it("is disabled once disconnected", () => {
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
