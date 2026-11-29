import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ConfirmDialog } from "@/components/admin/team/ConfirmDialog";
import { InviteDialog } from "@/components/admin/team/InviteDialog";
import { SetPasswordDialog } from "@/components/admin/team/SetPasswordDialog";
import {
  formatDate,
  roleBadgeClass,
  statusBadgeClass,
} from "@/components/admin/team/teamShared";
import { getApiErrorMessage } from "@/lib/api/errors";
import type { TeamMember } from "@/lib/api/team";

const api = vi.hoisted(() => ({
  inviteTeamMember: vi.fn(),
  setMemberPassword: vi.fn(),
}));

vi.mock("@/lib/api/team", () => ({
  inviteTeamMember: api.inviteTeamMember,
  setMemberPassword: api.setMemberPassword,
}));

const member: TeamMember = {
  member_id: "member-1",
  user_id: "user-1",
  name: "",
  email: "alice@example.com",
  role: "member",
  custom_role_id: null,
  status: "active",
  created_at: "2026-06-01T00:00:00Z",
  updated_at: "2026-06-01T00:00:00Z",
};

type RejectionListener = (reason: unknown, promise: Promise<unknown>) => void;

// Collects unhandled rejections so a test can check that none leaks.
function captureRejections() {
  const previous = process.listeners(
    "unhandledRejection",
  ) as RejectionListener[];
  process.removeAllListeners("unhandledRejection");
  const reasons: unknown[] = [];
  process.on("unhandledRejection", (reason) => {
    reasons.push(reason);
  });
  return {
    reasons,
    async restore() {
      await new Promise((resolve) => setTimeout(resolve, 20));
      process.removeAllListeners("unhandledRejection");
      for (const listener of previous) {
        process.on("unhandledRejection", listener);
      }
    },
  };
}

function wrap(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>{ui}</QueryClientProvider>,
  );
}

function fill(placeholder: string, value: string) {
  fireEvent.change(screen.getByPlaceholderText(placeholder), {
    target: { value },
  });
}

function submit(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}

function fillPasswords(password: string, confirm: string) {
  fill("Min 8 characters", password);
  fill("Repeat password", confirm);
}

describe("SetPasswordDialog", () => {
  let capture: ReturnType<typeof captureRejections> | null = null;

  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(async () => {
    await capture?.restore();
    capture = null;
  });

  function open() {
    const onClose = vi.fn();
    const onSuccess = vi.fn();
    wrap(
      <SetPasswordDialog
        member={member}
        onClose={onClose}
        onSuccess={onSuccess}
      />,
    );
    return { onClose, onSuccess };
  }

  it("identifies a nameless member and closes from either control", () => {
    const { onClose } = open();

    expect(screen.getByText("alice@example.com")).toBeInTheDocument();
    submit("Close dialog");
    submit("Cancel");
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("toggles both password fields between hidden and visible", () => {
    open();
    const first = screen.getByPlaceholderText("Min 8 characters");
    const second = screen.getByPlaceholderText("Repeat password");
    expect(first).toHaveAttribute("type", "password");

    submit("Show password");
    expect(first).toHaveAttribute("type", "text");
    expect(second).toHaveAttribute("type", "text");

    submit("Hide password");
    expect(first).toHaveAttribute("type", "password");
    expect(second).toHaveAttribute("type", "password");
  });

  it("rejects a short password", async () => {
    open();
    fillPasswords("short", "short");
    submit("Set password");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Password must be at least 8 characters",
    );
    expect(api.setMemberPassword).not.toHaveBeenCalled();
  });

  it("rejects mismatched passwords", async () => {
    open();
    fillPasswords("long-enough-1", "long-enough-2");
    submit("Set password");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Passwords do not match",
    );
    expect(api.setMemberPassword).not.toHaveBeenCalled();
  });

  it("disables submit while saving", async () => {
    api.setMemberPassword.mockReturnValue(new Promise(() => {}));
    open();
    fillPasswords("long-enough-1", "long-enough-1");
    submit("Set password");

    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("shows the API message when saving fails", async () => {
    capture = captureRejections();
    const error = new Error("password reused");
    api.setMemberPassword.mockRejectedValue(error);
    const { onSuccess } = open();
    fillPasswords("long-enough-1", "long-enough-1");
    submit("Set password");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      getApiErrorMessage(error),
    );
    expect(onSuccess).not.toHaveBeenCalled();
  });

  it("leaves no unhandled rejection when saving fails", async () => {
    capture = captureRejections();
    api.setMemberPassword.mockRejectedValue(new Error("password reused"));
    open();
    fillPasswords("long-enough-1", "long-enough-1");
    submit("Set password");
    await screen.findByRole("alert");
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(capture.reasons).toEqual([]);
  });
});

describe("InviteDialog", () => {
  let capture: ReturnType<typeof captureRejections> | null = null;

  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(async () => {
    await capture?.restore();
    capture = null;
  });

  function open() {
    const onSuccess = vi.fn();
    wrap(<InviteDialog onClose={vi.fn()} onSuccess={onSuccess} />);
    fill("colleague@company.com", "jane@example.com");
    return { onSuccess };
  }

  it("sends a trimmed name and shows progress", async () => {
    api.inviteTeamMember.mockReturnValue(new Promise(() => {}));
    open();
    fill("Jane Smith", "  Jane Roe  ");
    submit("Send invite");

    expect(
      await screen.findByRole("button", { name: "Sending…" }),
    ).toBeDisabled();
    await waitFor(() => expect(api.inviteTeamMember).toHaveBeenCalled());
    expect(api.inviteTeamMember.mock.calls[0][0]).toEqual({
      email: "jane@example.com",
      role: "member",
      name: "Jane Roe",
    });
  });

  it("shows the API message when the invite fails", async () => {
    capture = captureRejections();
    const error = new Error("already a member");
    api.inviteTeamMember.mockRejectedValue(error);
    const { onSuccess } = open();
    submit("Send invite");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      getApiErrorMessage(error),
    );
    expect(onSuccess).not.toHaveBeenCalled();
  });

  it("leaves no unhandled rejection when the invite fails", async () => {
    capture = captureRejections();
    api.inviteTeamMember.mockRejectedValue(new Error("already a member"));
    open();
    submit("Send invite");
    await screen.findByRole("alert");
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(capture.reasons).toEqual([]);
  });
});

describe("ConfirmDialog", () => {
  it("styles a revoke as non-destructive and reports both choices", () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    render(
      <ConfirmDialog
        action={{
          kind: "revoke",
          invitation: {
            invitation_id: "inv-1",
            organization_id: "org-1",
            email: "bob@example.com",
            role: "member",
            status: "pending",
            expires_at: "2026-12-20T00:00:00Z",
            invited_by_name: null,
            resend_count: 0,
            last_sent_at: null,
            accepted_at: null,
            revoked_at: null,
            created_at: "2026-11-13T00:00:00Z",
            updated_at: "2026-11-13T00:00:00Z",
          },
        }}
        onConfirm={onConfirm}
        onCancel={onCancel}
        isPending={false}
      />,
    );

    expect(
      screen.getByRole("alertdialog", {
        name: "Revoke invitation for bob@example.com?",
      }),
    ).toHaveTextContent("The invitation link will no longer be valid.");
    const revoke = screen.getByRole("button", { name: "Revoke" });
    expect(revoke).toHaveClass("bg-[#3525cd]");
    fireEvent.click(revoke);
    submit("Cancel");
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["remove", "Remove Ann?", "Remove"],
    ["deactivate", "Deactivate Ann?", "Deactivate"],
  ] as const)("names the member for %s", (kind, title, label) => {
    render(
      <ConfirmDialog
        action={{ kind, member: { ...member, name: "Ann" } }}
        onConfirm={vi.fn()}
        onCancel={vi.fn()}
        isPending={false}
      />,
    );

    expect(
      screen.getByRole("alertdialog", { name: title }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: label })).toHaveClass(
      "bg-rose-600",
    );
  });
});

describe("team display helpers", () => {
  it.each([
    ["owner", "bg-violet-100"],
    ["admin", "bg-blue-100"],
    ["member", "bg-emerald-100"],
    ["viewer", "bg-slate-100"],
    ["developer", "bg-amber-100"],
  ])("colours the %s role", (role, colour) => {
    expect(roleBadgeClass(role)).toContain(colour);
  });

  it.each([
    ["active", "bg-emerald-100"],
    ["invited", "bg-amber-100"],
    ["disabled", "bg-rose-100"],
    ["suspended", "bg-rose-100"],
    ["unknown", "bg-slate-100"],
  ])("colours the %s status", (status, colour) => {
    expect(statusBadgeClass(status)).toContain(colour);
  });

  it("formats dates with fallbacks for missing values and bad locales", () => {
    const value = "2026-06-15T12:00:00Z";

    expect(formatDate(null, "en")).toBe("—");
    expect(formatDate(undefined, "en")).toBe("—");
    expect(formatDate(value, "en")).toBe(
      new Date(value).toLocaleDateString("en"),
    );
    // An invalid locale tag throws a RangeError; the raw value is shown.
    expect(formatDate(value, "!!")).toBe(value);
  });
});
