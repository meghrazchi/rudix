import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminTeamPage } from "@/components/admin/AdminTeamPage";
import { MembersSection } from "@/components/admin/team/MembersSection";
import { useTeamController } from "@/components/admin/team/useTeamController";
import { getApiErrorMessage } from "@/lib/api/errors";
import { StepUpCancelledError } from "@/lib/auth/step-up";

const api = vi.hoisted(() => ({
  listTeamMembers: vi.fn(),
  updateTeamMemberRole: vi.fn(),
  removeTeamMember: vi.fn(),
  inviteTeamMember: vi.fn(),
  setMemberPassword: vi.fn(),
  listInvitations: vi.fn(),
  resendInvitation: vi.fn(),
  revokeInvitation: vi.fn(),
  deactivateTeamMember: vi.fn(),
  resetTeamMemberMfa: vi.fn(),
}));

const stepUp = vi.hoisted(() => ({ cancel: false, run: vi.fn() }));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: { role: "owner", userId: "actor-1", organizationId: "org-1" },
    },
  }),
}));

vi.mock("@/lib/auth/use-step-up", () => ({
  useStepUp: () => ({
    runWithStepUp: async <T,>(action: () => Promise<T>) => {
      stepUp.run();
      if (stepUp.cancel) throw new StepUpCancelledError();
      return action();
    },
    stepUpDialog: null,
  }),
}));

vi.mock("@/lib/api/team", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/team")>()),
  listTeamMembers: api.listTeamMembers,
  updateTeamMemberRole: api.updateTeamMemberRole,
  removeTeamMember: api.removeTeamMember,
  inviteTeamMember: api.inviteTeamMember,
  setMemberPassword: api.setMemberPassword,
  getTeamCapabilities: () => ({
    listMembersEnabled: true,
    inviteEnabled: true,
    updateRoleEnabled: true,
    removeMemberEnabled: true,
  }),
}));

vi.mock("@/lib/api/team-invitations", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/team-invitations")>()),
  listInvitations: api.listInvitations,
  resendInvitation: api.resendInvitation,
  revokeInvitation: api.revokeInvitation,
  deactivateTeamMember: api.deactivateTeamMember,
}));

vi.mock("@/lib/api/mfa", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/mfa")>()),
  resetTeamMemberMfa: api.resetTeamMemberMfa,
}));

function member(overrides: Record<string, unknown> = {}) {
  return {
    member_id: "member-1",
    user_id: "user-1",
    name: "Alice",
    email: "alice@example.com",
    role: "member",
    custom_role_id: null,
    status: "active",
    created_at: "2026-06-01T00:00:00Z",
    updated_at: "2026-06-01T00:00:00Z",
    ...overrides,
  };
}

function invitation(overrides: Record<string, unknown> = {}) {
  return {
    invitation_id: "inv-1",
    organization_id: "org-1",
    email: "bob@example.com",
    role: "member",
    status: "pending",
    expires_at: "2026-12-20T00:00:00Z",
    invited_by_name: "Alice",
    resend_count: 0,
    last_sent_at: null,
    accepted_at: null,
    revoked_at: null,
    created_at: "2026-11-13T00:00:00Z",
    updated_at: "2026-11-13T00:00:00Z",
    ...overrides,
  };
}

function seed({
  members = [member()],
  total,
  invitations = [],
}: {
  members?: ReturnType<typeof member>[];
  total?: number;
  invitations?: ReturnType<typeof invitation>[];
} = {}) {
  api.listTeamMembers.mockResolvedValue({
    items: members,
    total: total ?? members.length,
    limit: 20,
    offset: 0,
  });
  api.listInvitations.mockResolvedValue({
    items: invitations,
    total: invitations.length,
    limit: 100,
    offset: 0,
  });
}

function newClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
}

function renderPage() {
  return render(
    <QueryClientProvider client={newClient()}>
      <AdminTeamPage />
    </QueryClientProvider>,
  );
}

function click(name: string, container?: HTMLElement) {
  const scope = container ? within(container) : screen;
  fireEvent.click(scope.getByRole("button", { name }));
}

async function openConfirm(action: "Remove" | "Deactivate" | "Revoke") {
  fireEvent.click(await screen.findByRole("button", { name: action }));
  return screen.getByRole("alertdialog");
}

describe("team management controller", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    stepUp.cancel = false;
    seed();
  });

  it("debounces the search and sends role and status filters", async () => {
    seed({ members: [] });
    renderPage();
    await screen.findByText("No members found");

    fireEvent.change(screen.getByLabelText("Search members"), {
      target: { value: "  zed " },
    });
    expect(
      await screen.findByText("No members match “zed”"),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Filter by role"), {
      target: { value: "admin" },
    });
    fireEvent.change(screen.getByLabelText("Filter by status"), {
      target: { value: "invited" },
    });

    await waitFor(() =>
      expect(api.listTeamMembers).toHaveBeenLastCalledWith({
        limit: 20,
        offset: 0,
        search: "zed",
        role: "admin",
        status: "invited",
      }),
    );
  });

  it("pages forwards and backwards through members", async () => {
    seed({
      members: [member(), member({ member_id: "member-2", name: "Ben" })],
      total: 45,
    });
    renderPage();

    expect(await screen.findByText("1–2 of 45")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    // A click while the page refetches lands on a disabled button and is ignored, so
    // click again until the page has moved (the handlers are covered separately below).
    await waitFor(() => {
      if (screen.queryByText("1–2 of 45")) click("Next");
      expect(screen.getByText("21–22 of 45")).toBeInTheDocument();
    });
    expect(api.listTeamMembers).toHaveBeenLastCalledWith(
      expect.objectContaining({ offset: 20 }),
    );
    await waitFor(() => {
      if (screen.queryByText("21–22 of 45")) click("Previous");
      expect(screen.getByText("1–2 of 45")).toBeInTheDocument();
    });
  });

  it("steps the page index from the Previous and Next buttons", async () => {
    seed({ members: [member()], total: 45 });
    const client = newClient();
    const { result } = renderHook(() => useTeamController(), {
      wrapper: ({ children }: { children: React.ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    });
    await waitFor(() => expect(result.current.membersTotal).toBe(45));
    const setPageIndex = vi.fn();
    render(
      <QueryClientProvider client={client}>
        <MembersSection
          ctl={{
            ...result.current,
            setPageIndex,
            offset: 20,
            hasPrev: true,
            hasNext: true,
            membersQuery: {
              ...result.current.membersQuery,
              isFetching: false,
            } as typeof result.current.membersQuery,
          }}
        />
      </QueryClientProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    const [[previous], [next]] = setPageIndex.mock.calls as [
      [(page: number) => number],
      [(page: number) => number],
    ];
    expect(previous(1)).toBe(0);
    expect(previous(0)).toBe(0);
    expect(next(1)).toBe(2);
  });

  it("retries failed member and invitation loads", async () => {
    api.listTeamMembers.mockRejectedValueOnce(new Error("members down"));
    api.listInvitations.mockRejectedValueOnce(new Error("invites down"));
    renderPage();

    await screen.findByText("members down");
    await screen.findByText("invites down");
    for (const button of screen.getAllByRole("button", { name: "Retry" })) {
      fireEvent.click(button);
    }

    expect(await screen.findByText("alice@example.com")).toBeInTheDocument();
    expect(
      await screen.findByText("No pending invitations"),
    ).toBeInTheDocument();
  });

  it("saves a changed role and confirms it", async () => {
    api.updateTeamMemberRole.mockResolvedValue({});
    renderPage();

    const select = await screen.findByLabelText("Role for alice@example.com");
    expect(
      screen.queryByRole("button", { name: "Save" }),
    ).not.toBeInTheDocument();
    fireEvent.change(select, { target: { value: "viewer" } });
    click("Save");

    expect(await screen.findByText("Role updated.")).toHaveClass(
      "text-emerald-800",
    );
    expect(api.updateTeamMemberRole).toHaveBeenCalledWith("member-1", {
      role: "viewer",
    });
  });

  it("shows the API message when a role change fails", async () => {
    const error = new Error("role locked");
    api.updateTeamMemberRole.mockRejectedValue(error);
    renderPage();

    fireEvent.change(
      await screen.findByLabelText("Role for alice@example.com"),
      { target: { value: "admin" } },
    );
    click("Save");

    expect(await screen.findByText(getApiErrorMessage(error))).toHaveClass(
      "text-rose-800",
    );
  });

  it("stays quiet when the role step-up is cancelled", async () => {
    stepUp.cancel = true;
    renderPage();
    await screen.findByText("No pending invitations");

    fireEvent.change(
      await screen.findByLabelText("Role for alice@example.com"),
      { target: { value: "admin" } },
    );
    click("Save");

    await waitFor(() => expect(stepUp.run).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Save" })).toBeEnabled(),
    );
    expect(api.updateTeamMemberRole).not.toHaveBeenCalled();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("shows owners as a fixed badge", async () => {
    seed({ members: [member({ role: "owner", email: "own@example.com" })] });
    renderPage();

    const row = (await screen.findByText("own@example.com")).closest("tr");
    expect(within(row as HTMLElement).getByText("Owner")).toHaveClass(
      "bg-violet-100",
    );
    expect(
      within(row as HTMLElement).queryByRole("combobox"),
    ).not.toBeInTheDocument();
  });

  it.each([
    ["Remove", "removeTeamMember", "member-1", "Member removed."],
    ["Deactivate", "deactivateTeamMember", "member-1", "Member deactivated."],
    ["Revoke", "revokeInvitation", "inv-1", "Invitation revoked."],
  ] as const)(
    "confirms %s and closes the dialog",
    async (action, call, id, message) => {
      seed({
        members: action === "Revoke" ? [] : [member({ name: "" })],
        invitations: action === "Revoke" ? [invitation()] : [],
      });
      api[call].mockResolvedValue({});
      renderPage();

      const dialog = await openConfirm(action);
      // A member without a name is identified by email.
      expect(dialog.getAttribute("aria-label")).toContain(
        action === "Revoke" ? "bob@example.com" : "alice@example.com",
      );
      click(action, dialog);

      expect(await screen.findByText(message)).toBeInTheDocument();
      expect(api[call]).toHaveBeenCalledWith(id);
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    },
  );

  it.each([
    ["Remove", "removeTeamMember"],
    ["Deactivate", "deactivateTeamMember"],
    ["Revoke", "revokeInvitation"],
  ] as const)("reports a failed %s", async (action, call) => {
    seed({
      members: action === "Revoke" ? [] : [member()],
      invitations: action === "Revoke" ? [invitation()] : [],
    });
    const error = new Error(`${action} refused`);
    api[call].mockRejectedValue(error);
    renderPage();

    click(action, await openConfirm(action));

    expect(await screen.findByText(getApiErrorMessage(error))).toHaveClass(
      "text-rose-800",
    );
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("locks the confirm dialog while the request runs", async () => {
    api.removeTeamMember.mockReturnValue(new Promise(() => {}));
    renderPage();

    const dialog = await openConfirm("Remove");
    click("Remove", dialog);

    expect(
      await within(dialog).findByRole("button", { name: "Working…" }),
    ).toBeDisabled();
    expect(
      within(dialog).getByRole("button", { name: "Cancel" }),
    ).toBeDisabled();
  });

  it("lists invitation details and resends", async () => {
    seed({
      members: [],
      invitations: [
        invitation({
          role: "security_admin",
          invited_by_name: null,
          resend_count: 2,
        }),
        invitation({
          invitation_id: "inv-2",
          email: "cat@example.com",
          role: "billing_admin",
        }),
      ],
    });
    api.resendInvitation.mockResolvedValue({});
    renderPage();

    const first = (await screen.findByText("bob@example.com")).closest(
      "tr",
    ) as HTMLElement;
    expect(within(first).getByText("Security Admin")).toBeInTheDocument();
    expect(within(first).getByText("—")).toBeInTheDocument();
    expect(within(first).getByText("3×")).toBeInTheDocument();
    const second = screen
      .getByText("cat@example.com")
      .closest("tr") as HTMLElement;
    expect(within(second).getByText("Billing Admin")).toBeInTheDocument();
    expect(within(second).getByText("1×")).toBeInTheDocument();

    click("Resend", second);
    expect(await screen.findByText("Invitation resent.")).toBeInTheDocument();
    expect(api.resendInvitation).toHaveBeenCalledWith("inv-2");
  });

  it("reports a failed resend", async () => {
    seed({ members: [], invitations: [invitation()] });
    const error = new Error("mail bounced");
    api.resendInvitation.mockRejectedValue(error);
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Resend" }));

    expect(await screen.findByText(getApiErrorMessage(error))).toHaveClass(
      "text-rose-800",
    );
  });

  it("opens the invite dialog from the onboarding nudge and closes it", async () => {
    renderPage();

    click("Send an invite →");
    const dialog = screen.getByRole("dialog", { name: "Invite team member" });
    click("Close dialog", dialog);

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("closes the invite dialog and confirms a sent invite", async () => {
    api.inviteTeamMember.mockResolvedValue({});
    renderPage();

    click("Invite member");
    fireEvent.change(screen.getByPlaceholderText("colleague@company.com"), {
      target: { value: "New@Example.com" },
    });
    click("Send invite");

    expect(await screen.findByText("Invitation sent.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("sets a password from the member row and can be dismissed", async () => {
    api.setMemberPassword.mockResolvedValue(undefined);
    renderPage();

    fireEvent.click(
      await screen.findByRole("button", { name: "Set password" }),
    );
    let dialog = screen.getByRole("dialog", { name: "Set member password" });
    click("Cancel", dialog);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    click("Set password");
    dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByPlaceholderText("Min 8 characters"), {
      target: { value: "long-enough-1" },
    });
    fireEvent.change(within(dialog).getByPlaceholderText("Repeat password"), {
      target: { value: "long-enough-1" },
    });
    click("Set password", dialog);

    expect(await screen.findByText("Password updated.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.setMemberPassword).toHaveBeenCalledWith(
      "member-1",
      "long-enough-1",
    );
  });

  it("keeps the MFA dialog open, without an error, on a cancelled step-up", async () => {
    stepUp.cancel = true;
    seed({ members: [member({ name: "" })] });
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Reset MFA" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent(
      "alice@example.com will be signed out everywhere",
    );
    fireEvent.change(within(dialog).getByLabelText("Reason"), {
      target: { value: "lost phone" },
    });
    click("Reset", dialog);

    await waitFor(() => expect(stepUp.run).toHaveBeenCalled());
    await waitFor(() =>
      expect(
        within(dialog).getByRole("button", { name: "Reset" }),
      ).toBeEnabled(),
    );
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    expect(api.resetTeamMemberMfa).not.toHaveBeenCalled();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shows progress while MFA is being reset", async () => {
    api.resetTeamMemberMfa.mockReturnValue(new Promise(() => {}));
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Reset MFA" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Reason"), {
      target: { value: "lost phone" },
    });
    click("Reset", dialog);

    expect(
      await within(dialog).findByRole("button", { name: "Resetting…" }),
    ).toBeDisabled();
  });

  it("does nothing when confirming without a pending action", () => {
    const client = newClient();
    const { result } = renderHook(() => useTeamController(), {
      wrapper: ({ children }: { children: React.ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    });

    act(() => result.current.handleConfirm());

    expect(api.removeTeamMember).not.toHaveBeenCalled();
    expect(api.deactivateTeamMember).not.toHaveBeenCalled();
    expect(api.revokeInvitation).not.toHaveBeenCalled();
  });
});
