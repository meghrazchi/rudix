import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { PolicyEditor } from "@/components/collections/PolicyEditor";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

const mockApi = vi.hoisted(() => ({
  getCollectionPolicy: vi.fn(),
  updateCollectionPolicy: vi.fn(),
  listTeamMembers: vi.fn(),
  listMembersEnabled: true,
}));

vi.mock("@/lib/api/collections", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/collections")>();
  return {
    ...actual,
    getCollectionPolicy: (...args: unknown[]) =>
      mockApi.getCollectionPolicy(...args),
    updateCollectionPolicy: (...args: unknown[]) =>
      mockApi.updateCollectionPolicy(...args),
  };
});

vi.mock("@/lib/api/team", () => ({
  getTeamCapabilities: () => ({
    listMembersEnabled: mockApi.listMembersEnabled,
  }),
  listTeamMembers: (...args: unknown[]) => mockApi.listTeamMembers(...args),
}));

type Grant = { grantee_type: "role" | "member"; grantee_value: string };

function policy(access_policy: string, grants: Grant[] = []) {
  return { collection_id: "col-1", access_policy, grants };
}

function member(index: number, role = "member", userId = `u-${index}`) {
  return {
    member_id: `m-${index}`,
    user_id: userId,
    name: `Person ${index}`,
    email: `person${index}@example.com`,
    role,
    status: "active",
  };
}

function memberList(items: unknown[]) {
  return { items, total: items.length, limit: 50, offset: 0 };
}

function renderEditor() {
  return renderWithProviders(
    <PolicyEditor collectionId="col-1" collectionName="Engineering" />,
    { queryClient: createTestQueryClient() },
  );
}

async function modeSelect(): Promise<HTMLSelectElement> {
  return (await screen.findByRole("combobox")) as HTMLSelectElement;
}

beforeEach(() => {
  vi.clearAllMocks();
  mockApi.listMembersEnabled = true;
  mockApi.getCollectionPolicy.mockResolvedValue(policy("org_wide"));
  mockApi.updateCollectionPolicy.mockResolvedValue(policy("org_wide"));
  mockApi.listTeamMembers.mockResolvedValue(
    memberList([member(1), member(2, "viewer")]),
  );
});

describe("PolicyEditor query states", () => {
  it("shows the loading state while the policy is pending", () => {
    mockApi.getCollectionPolicy.mockReturnValue(new Promise(() => {}));
    renderEditor();
    expect(screen.getByText("Loading access policy…")).toBeInTheDocument();
  });

  it("shows a forbidden state with the trace id on 403", async () => {
    mockApi.getCollectionPolicy.mockRejectedValue(
      Object.assign(new Error("nope"), { status: 403, requestId: "req-403" }),
    );
    renderEditor();
    expect(await screen.findByText("Policy access denied")).toBeInTheDocument();
    expect(screen.getByText("req-403")).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  });

  it("shows an error with a retry that refetches the policy", async () => {
    mockApi.getCollectionPolicy.mockRejectedValueOnce(new Error("boom"));
    renderEditor();
    expect(await screen.findByText("boom")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await modeSelect()).toHaveValue("org_wide");
    expect(mockApi.getCollectionPolicy).toHaveBeenCalledTimes(2);
  });
});

describe("PolicyEditor status line", () => {
  it.each<[string, Grant[], string]>([
    ["org_wide", [], "All organization members currently have access."],
    ["admin_only", [], "Only owners and admins have access."],
    ["selected_roles", [], "Only admins have access."],
    [
      "selected_roles",
      [{ grantee_type: "role", grantee_value: "member" }],
      "Granted to: admins, members.",
    ],
    [
      "selected_members",
      [],
      "No members explicitly granted — only admins have access.",
    ],
    [
      "selected_members",
      [
        { grantee_type: "member", grantee_value: "u-1" },
        { grantee_type: "member", grantee_value: "u-2" },
      ],
      "2 members explicitly granted access.",
    ],
  ])("describes a saved %s policy", async (mode, grants, expected) => {
    mockApi.getCollectionPolicy.mockResolvedValue(policy(mode, grants));
    renderEditor();
    expect(await screen.findByText(expected)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Save policy" }),
    ).not.toBeInTheDocument();
  });

  it("pluralizes every granted role", async () => {
    mockApi.getCollectionPolicy.mockResolvedValue(
      policy("selected_roles", [
        { grantee_type: "role", grantee_value: "member" },
        { grantee_type: "role", grantee_value: "viewer" },
      ]),
    );
    renderEditor();
    await screen.findByRole("combobox");
    expect(
      await screen.findByText(
        "Granted to: admins, members, viewers.",
        {},
        { timeout: 300 },
      ),
    ).toBeInTheDocument();
  });
});

describe("PolicyEditor editing", () => {
  it("warns when restricting an org-wide collection and saves role grants", async () => {
    renderEditor();
    await userEvent.selectOptions(await modeSelect(), "selected_roles");

    expect(
      screen.getByText(
        "Restricting Engineering will remove access for members who currently have it.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText("No roles selected — only admins will have access."),
    ).toBeInTheDocument();

    const memberBox = screen.getByRole("checkbox", { name: "Member" });
    const viewerBox = screen.getByRole("checkbox", { name: "Viewer" });
    await userEvent.click(memberBox);
    await userEvent.click(viewerBox);
    await userEvent.click(viewerBox);
    expect(memberBox).toBeChecked();
    expect(viewerBox).not.toBeChecked();

    mockApi.getCollectionPolicy.mockResolvedValue(
      policy("selected_roles", [
        { grantee_type: "role", grantee_value: "member" },
      ]),
    );
    await userEvent.click(screen.getByRole("button", { name: "Save policy" }));

    await waitFor(() =>
      expect(mockApi.updateCollectionPolicy).toHaveBeenCalledWith("col-1", {
        access_policy: "selected_roles",
        grants: [{ grantee_type: "role", grantee_value: "member" }],
      }),
    );
    expect(
      await screen.findByText("Granted to: admins, members."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Save policy" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/Restricting Engineering/)).toBeNull();
  });

  it("sends no grants for an admin-only policy", async () => {
    mockApi.getCollectionPolicy.mockResolvedValue(
      policy("selected_roles", [
        { grantee_type: "role", grantee_value: "viewer" },
      ]),
    );
    renderEditor();
    await userEvent.selectOptions(await modeSelect(), "admin_only");
    // Already restricted, so no warning.
    expect(screen.queryByText(/Restricting Engineering/)).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Save policy" }));

    await waitFor(() =>
      expect(mockApi.updateCollectionPolicy).toHaveBeenCalledWith("col-1", {
        access_policy: "admin_only",
        grants: [],
      }),
    );
  });

  it("saves member grants and lists only non-admin members", async () => {
    mockApi.listTeamMembers.mockResolvedValue(
      memberList([
        member(1),
        member(2, "owner"),
        member(3, "admin"),
        member(4, "member", ""),
        member(5, "viewer"),
      ]),
    );
    renderEditor();
    await userEvent.selectOptions(await modeSelect(), "selected_members");

    const first = await screen.findByRole("checkbox", { name: /Person 1/ });
    expect(screen.queryByText("Person 2")).not.toBeInTheDocument();
    expect(screen.queryByText("Person 3")).not.toBeInTheDocument();
    expect(screen.queryByText("Person 4")).not.toBeInTheDocument();
    expect(
      screen.getByText("No members selected — only admins will have access."),
    ).toBeInTheDocument();

    const fifth = screen.getByRole("checkbox", { name: /Person 5/ });
    await userEvent.click(first);
    await userEvent.click(fifth);
    await userEvent.click(fifth);
    expect(first).toBeChecked();
    expect(fifth).not.toBeChecked();

    await userEvent.click(screen.getByRole("button", { name: "Save policy" }));

    await waitFor(() =>
      expect(mockApi.updateCollectionPolicy).toHaveBeenCalledWith("col-1", {
        access_policy: "selected_members",
        grants: [{ grantee_type: "member", grantee_value: "u-1" }],
      }),
    );
  });

  it("restores the saved policy and grants on discard", async () => {
    mockApi.getCollectionPolicy.mockResolvedValue(
      policy("selected_members", [
        { grantee_type: "member", grantee_value: "u-1" },
        { grantee_type: "role", grantee_value: "viewer" },
      ]),
    );
    renderEditor();
    const first = await screen.findByRole("checkbox", { name: /Person 1/ });
    await waitFor(() => expect(first).toBeChecked());
    await userEvent.click(first);
    await userEvent.selectOptions(await modeSelect(), "selected_roles");
    await userEvent.click(screen.getByRole("checkbox", { name: "Viewer" }));

    await userEvent.click(screen.getByRole("button", { name: "Discard" }));

    expect(await modeSelect()).toHaveValue("selected_members");
    expect(screen.getByRole("checkbox", { name: /Person 1/ })).toBeChecked();
    expect(
      screen.queryByRole("button", { name: "Discard" }),
    ).not.toBeInTheDocument();
    await userEvent.selectOptions(await modeSelect(), "selected_roles");
    expect(screen.getByRole("checkbox", { name: "Viewer" })).toBeChecked();
    expect(mockApi.updateCollectionPolicy).not.toHaveBeenCalled();
  });

  it("disables both buttons while saving", async () => {
    mockApi.updateCollectionPolicy.mockReturnValue(new Promise(() => {}));
    renderEditor();
    await userEvent.selectOptions(await modeSelect(), "admin_only");
    await userEvent.click(screen.getByRole("button", { name: "Save policy" }));

    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
    expect(screen.getByRole("button", { name: "Discard" })).toBeDisabled();
  });

  it("shows the save error and clears it on discard", async () => {
    mockApi.updateCollectionPolicy.mockRejectedValue(new Error("save failed"));
    renderEditor();
    await userEvent.selectOptions(await modeSelect(), "admin_only");
    await userEvent.click(screen.getByRole("button", { name: "Save policy" }));

    expect(await screen.findByText("save failed")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Discard" }));
    expect(screen.queryByText("save failed")).not.toBeInTheDocument();
    expect(await modeSelect()).toHaveValue("org_wide");
  });
});

describe("PolicyEditor member picker states", () => {
  beforeEach(() => {
    mockApi.getCollectionPolicy.mockResolvedValue(policy("selected_members"));
  });

  it("explains how to enable the picker when listing is unavailable", async () => {
    mockApi.listMembersEnabled = false;
    renderEditor();

    expect(
      await screen.findByText("NEXT_PUBLIC_TEAM_MEMBERS_LIST_URL"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("searchbox")).not.toBeInTheDocument();
    expect(screen.queryByTestId("load-more-count")).not.toBeInTheDocument();
    expect(screen.queryByText(/No members selected/)).not.toBeInTheDocument();
    expect(mockApi.listTeamMembers).not.toHaveBeenCalled();
  });

  it("shows member loading without the footer", async () => {
    mockApi.listTeamMembers.mockReturnValue(new Promise(() => {}));
    renderEditor();

    expect(await screen.findByText("Loading members…")).toBeInTheDocument();
    expect(screen.queryByTestId("load-more-count")).not.toBeInTheDocument();
  });

  it("shows an empty state when only admins exist", async () => {
    mockApi.listTeamMembers.mockResolvedValue(
      memberList([member(1, "owner"), member(2, "admin")]),
    );
    renderEditor();

    expect(await screen.findByText("No eligible members.")).toBeInTheDocument();
    expect(
      screen.getByText("All members are admins who already have access."),
    ).toBeInTheDocument();
  });
});
