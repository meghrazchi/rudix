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
import { useTeamController } from "@/components/admin/team/useTeamController";
import { getApiErrorMessage, normalizeApiError } from "@/lib/api/errors";
import { StepUpCancelledError } from "@/lib/auth/step-up";
import { setAddress } from "@/test/live-navigation";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";

vi.mock("next/navigation", () => import("@/test/live-navigation"));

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
  reactivateTeamMember: vi.fn(),
  resetTeamMemberMfa: vi.fn(),
}));

const actor = vi.hoisted(() => ({ role: "owner" }));

const stepUp = vi.hoisted(() => ({ cancel: false, run: vi.fn() }));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        role: actor.role,
        userId: "actor-1",
        organizationId: "org-1",
      },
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
  reactivateTeamMember: api.reactivateTeamMember,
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
  await chooseRowAction(action);
  const dialog = screen.getByRole("dialog");
  // Only the removal of a member asks for the email.
  const typed = within(dialog).queryByRole("textbox");
  expect(Boolean(typed)).toBe(action === "Remove");
  if (typed)
    fireEvent.change(typed, { target: { value: "alice@example.com" } });
  return dialog;
}

const showInvitations = () =>
  setAddress("/admin/people/members?tab=invitations");

async function chooseRole(value: string) {
  await chooseRowAction("Change role");
  fireEvent.change(screen.getByLabelText("Role for alice@example.com"), {
    target: { value },
  });
}

describe("team management controller", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    stepUp.cancel = false;
    actor.role = "owner";
    setAddress("/admin/people/members");
    seed();
  });

  it("debounces the search and sends role and status filters", async () => {
    seed({ members: [] });
    renderPage();
    await screen.findByText("No members found");

    fireEvent.change(screen.getByRole("searchbox"), {
      target: { value: "  zed " },
    });
    expect(await screen.findByText("Nothing matches")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Role"), {
      target: { value: "admin" },
    });
    fireEvent.change(screen.getByLabelText("Status"), {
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
    click("Remove filter Role");
    click("Remove filter Status");
    await waitFor(() =>
      expect(api.listTeamMembers).toHaveBeenLastCalledWith({
        limit: 20,
        offset: 0,
        search: "zed",
      }),
    );
  });

  it("pages forwards and backwards through members", async () => {
    seed({
      members: [member(), member({ member_id: "member-2", name: "Ben" })],
      total: 45,
    });
    renderPage();

    expect(await screen.findByText("1 to 20 of 45")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Previous page" }),
    ).toBeDisabled();
    click("Next page");
    expect(await screen.findByText("21 to 40 of 45")).toBeInTheDocument();
    expect(api.listTeamMembers).toHaveBeenLastCalledWith(
      expect.objectContaining({ offset: 20 }),
    );
    click("Previous page");
    expect(await screen.findByText("1 to 20 of 45")).toBeInTheDocument();
  });

  it("retries failed member and invitation loads", async () => {
    api.listTeamMembers.mockRejectedValueOnce(new Error("members down"));
    api.listInvitations.mockRejectedValueOnce(new Error("invites down"));
    renderPage();

    await screen.findByText("members down");
    click("Retry");
    expect(await screen.findByText("alice@example.com")).toBeInTheDocument();

    act(showInvitations);
    await screen.findByText("invites down");
    click("Retry");
    expect(
      await screen.findByText("No pending invitations"),
    ).toBeInTheDocument();
  });

  it("saves a changed role and confirms it", async () => {
    api.updateTeamMemberRole.mockResolvedValue({});
    renderPage();

    await chooseRole("member");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Role for alice@example.com"), {
      target: { value: "viewer" },
    });
    click("Save");

    expect(await screen.findByText("Role updated.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.updateTeamMemberRole).toHaveBeenCalledWith("member-1", {
      role: "viewer",
    });
  });

  it("shows the API message when a role change fails", async () => {
    const error = new Error("role locked");
    api.updateTeamMemberRole.mockRejectedValue(error);
    renderPage();

    await chooseRole("admin");
    expect(screen.getByText(/Admins can manage people/)).toBeInTheDocument();
    click("Save");

    const dialog = screen.getByRole("dialog");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      getApiErrorMessage(error),
    );
    click("Cancel", dialog);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("marks a suspended member without a name", async () => {
    stepUp.cancel = false;
    seed({ members: [member({ name: "", status: "suspended" })] });
    renderPage();
    expect(await screen.findByText("Suspended")).toBeInTheDocument();
    await chooseRowAction("Change role");
    expect(
      screen.getByRole("dialog", {
        name: "Change the role of alice@example.com",
      }),
    ).toBeInTheDocument();
  });

  it("stays quiet when the role step-up is cancelled", async () => {
    stepUp.cancel = true;
    renderPage();
    await chooseRole("admin");
    expect(screen.getByText(/Admins can manage people/)).toBeInTheDocument();
    click("Save");

    await waitFor(() => expect(stepUp.run).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Save" })).toBeEnabled(),
    );
    expect(api.updateTeamMemberRole).not.toHaveBeenCalled();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("offers neither a role change nor removal for owners", async () => {
    seed({ members: [member({ role: "owner", email: "own@example.com" })] });
    renderPage();

    await openRowMenu();
    expect(screen.getByRole("cell", { name: "Owner" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Set password" }),
    ).toBeInTheDocument();
    for (const name of ["Change role", "Deactivate", "Remove"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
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
      if (action === "Revoke") showInvitations();
      renderPage();

      const dialog = await openConfirm(action);
      // A member without a name is identified by email.
      expect(within(dialog).getByRole("heading")).toHaveTextContent(
        action === "Revoke" ? "bob@example.com" : "alice@example.com",
      );
      click(action, dialog);

      expect(await screen.findByText(message)).toBeInTheDocument();
      expect(api[call]).toHaveBeenCalledWith(id);
      expect(stepUp.run).toHaveBeenCalledTimes(action === "Revoke" ? 0 : 1);
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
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
    if (action === "Revoke") showInvitations();
    renderPage();

    click(action, await openConfirm(action));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      getApiErrorMessage(error),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    click("Dismiss");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it.each([
    ["Remove", "removeTeamMember"],
    ["Deactivate", "deactivateTeamMember"],
  ] as const)(
    "changes nothing when the step-up for %s is cancelled",
    async (action, call) => {
      stepUp.cancel = true;
      renderPage();
      click(action, await openConfirm(action));
      await waitFor(() =>
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
      );
      expect(stepUp.run).toHaveBeenCalled();
      expect(api[call]).not.toHaveBeenCalled();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    },
  );

  it.each(["active", "disabled"])(
    "offers an admin nothing for an owner who is %s",
    async (status) => {
      actor.role = "admin";
      seed({
        members: [
          member({ role: "owner", status }),
          member({
            member_id: "member-2",
            email: "bill@example.com",
            role: "billing_admin",
          }),
        ],
      });
      renderPage();
      await screen.findByText("alice@example.com");
      // Only the other member has a menu.
      await openRowMenu();
      for (const name of ["Change role", "Set password", "Deactivate"]) {
        expect(screen.getByRole("button", { name })).toBeInTheDocument();
      }
      expect(
        screen.queryByRole("button", { name: "Activate" }),
      ).not.toBeInTheDocument();
    },
  );

  it.each([
    ["member_not_manageable", "This member has more permissions than you."],
    ["role_not_grantable", "You can only give a role whose permissions"],
  ])("explains the refusal %s", async (code, text) => {
    api.updateTeamMemberRole.mockRejectedValue(
      normalizeApiError({ status: 403, payload: { detail: { code } } }),
    );
    renderPage();
    await chooseRole("admin");
    click("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
  });

  it("points to removal when the account belongs elsewhere", async () => {
    api.deactivateTeamMember.mockRejectedValue(
      normalizeApiError({
        status: 403,
        payload: { detail: { code: "foreign_identity" } },
      }),
    );
    renderPage();
    click("Deactivate", await openConfirm("Deactivate"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "You can remove the member from your organization instead.",
    );
  });

  it("activates a deactivated member again, after a step-up", async () => {
    seed({ members: [member({ status: "disabled" })] });
    api.reactivateTeamMember.mockResolvedValue({});
    renderPage();
    await openRowMenu();
    expect(
      screen.queryByRole("button", { name: "Deactivate" }),
    ).not.toBeInTheDocument();
    click("Activate");
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("heading")).toHaveTextContent(
      "Activate Alice again?",
    );
    click("Activate", dialog);
    expect(await screen.findByText("Member activated.")).toBeInTheDocument();
    expect(api.reactivateTeamMember).toHaveBeenCalledWith("member-1");
    expect(stepUp.run).toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("reports a refused activation, but not a cancelled step-up", async () => {
    seed({ members: [member({ status: "disabled", role: "owner" })] });
    const error = new Error("refused");
    api.reactivateTeamMember.mockRejectedValue(error);
    renderPage();
    await chooseRowAction("Activate");
    click("Activate", screen.getByRole("dialog"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      getApiErrorMessage(error),
    );
    click("Dismiss");
    stepUp.cancel = true;
    await chooseRowAction("Activate");
    click("Activate", screen.getByRole("dialog"));
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("locks the confirm dialog while the request runs", async () => {
    api.removeTeamMember.mockReturnValue(new Promise(() => {}));
    renderPage();

    const dialog = await openConfirm("Remove");
    click("Remove", dialog);

    expect(
      await within(dialog).findByRole("button", { name: "Remove", busy: true }),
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
    showInvitations();
    renderPage();

    const first = (await screen.findByText("bob@example.com")).closest(
      "tr",
    ) as HTMLElement;
    expect(within(first).getByText("Security Admin")).toBeInTheDocument();
    expect(within(first).getByText("-")).toBeInTheDocument();
    expect(within(first).getByText("3 times")).toBeInTheDocument();
    const second = screen
      .getByText("cat@example.com")
      .closest("tr") as HTMLElement;
    expect(within(second).getByText("Billing Admin")).toBeInTheDocument();
    expect(within(second).getByText("Once")).toBeInTheDocument();

    await chooseRowAction("Resend", "cat@example.com");
    expect(await screen.findByText("Invitation resent.")).toBeInTheDocument();
    expect(api.resendInvitation).toHaveBeenCalledWith("inv-2");
  });

  it("reports a failed resend", async () => {
    seed({ members: [], invitations: [invitation()] });
    const error = new Error("mail bounced");
    api.resendInvitation.mockRejectedValue(error);
    showInvitations();
    renderPage();

    await chooseRowAction("Resend");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      getApiErrorMessage(error),
    );
  });

  it("opens the invite dialog from the onboarding nudge and closes it", async () => {
    renderPage();

    fireEvent.click(
      await screen.findByRole("button", { name: "Send an invite" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Invite team member",
    });
    click("Close", dialog);

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("closes the invite dialog and confirms a sent invite", async () => {
    api.inviteTeamMember.mockResolvedValue({});
    renderPage();

    click("Invite member");
    fireEvent.change(
      await screen.findByPlaceholderText("colleague@company.com"),
      {
        target: { value: "New@Example.com" },
      },
    );
    click("Send invite");

    expect(await screen.findByText("Invitation sent.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("sets a password from the member row and can be dismissed", async () => {
    api.setMemberPassword.mockResolvedValue(undefined);
    renderPage();

    await chooseRowAction("Set password");
    let dialog = await screen.findByRole("dialog", {
      name: "Set member password",
    });
    click("Cancel", dialog);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await chooseRowAction("Set password");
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

    await chooseRowAction("Reset MFA");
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

    await chooseRowAction("Reset MFA");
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
