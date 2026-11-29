import { screen, within } from "@testing-library/react";
import { fireEvent } from "@testing-library/react";
import { createRef } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getMe: vi.fn(),
  meEnabled: true,
}));

vi.mock("@/lib/api/profile", () => ({
  getMe: mocks.getMe,
  getProfileCapabilities: () => ({ meEnabled: mocks.meEnabled }),
}));

import { ProfileMenu } from "@/components/layout/ProfileMenu";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { renderWithProviders } from "@/test/render";

function session(
  over: Partial<AuthenticatedSession> = {},
): AuthenticatedSession {
  return {
    userId: "user-123",
    email: "jane.doe@example.com",
    role: "member",
    organizationId: "org-1",
    organizationName: "Acme",
    ...over,
  };
}

function renderMenu(
  sessionOver: Partial<AuthenticatedSession> = {},
  props: { isOpen?: boolean } = {},
) {
  const handlers = {
    onToggle: vi.fn(),
    onClose: vi.fn(),
    onSignOut: vi.fn(),
  };
  const view = renderWithProviders(
    <ProfileMenu
      session={session(sessionOver)}
      isOpen={props.isOpen ?? true}
      menuRef={createRef<HTMLDivElement>()}
      {...handlers}
    />,
  );
  return { ...handlers, ...view };
}

beforeEach(() => {
  mocks.getMe.mockReset();
  mocks.getMe.mockResolvedValue({ name: null, avatarUrl: null });
  mocks.meEnabled = true;
});

describe("ProfileMenu trigger", () => {
  it("derives name and two letter initials from the email local part", () => {
    renderMenu({}, { isOpen: false });
    const button = screen.getByRole("button", { name: /JD/ });
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("menu")).toBeNull();
    fireEvent.click(button);
  });

  it("calls onToggle when clicked", () => {
    const { onToggle } = renderMenu({}, { isOpen: false });
    fireEvent.click(screen.getByRole("button"));
    expect(onToggle).toHaveBeenCalledTimes(1);
  });

  it("uses a single part name for two initials and U for empty names", () => {
    const { unmount } = renderMenu(
      { email: "alice@example.com" },
      {
        isOpen: false,
      },
    );
    expect(screen.getByRole("button")).toHaveTextContent("AL");
    unmount();
    renderMenu({ email: "..@example.com" }, { isOpen: false });
    expect(screen.getByRole("button")).toHaveTextContent("U");
  });

  it("falls back to the raw email without an at sign and to the user id", () => {
    const { unmount } = renderMenu({ email: "plainname" }, { isOpen: false });
    expect(screen.getByRole("button")).toHaveTextContent("PL");
    unmount();
    renderMenu({ email: null }, { isOpen: false });
    expect(screen.getByRole("button")).toHaveTextContent("U1");
  });

  it("prefers the profile name and shows the avatar when available", async () => {
    mocks.getMe.mockResolvedValue({
      name: "Jane Q Doe",
      avatarUrl: "https://cdn.example.com/a.png",
    });
    renderMenu({}, { isOpen: false });
    const avatar = await screen.findByRole("img", { name: "Jane Q Doe" });
    expect(avatar).toHaveAttribute("src", "https://cdn.example.com/a.png");
  });

  it("shows initials from the profile name before an avatar exists", async () => {
    mocks.getMe.mockResolvedValue({ name: "Jane Q Doe", avatarUrl: null });
    renderMenu({}, { isOpen: false });
    await vi.waitFor(() =>
      expect(screen.getByRole("button")).toHaveTextContent("JQ"),
    );
  });

  it("does not request the profile when the endpoint is disabled", () => {
    mocks.meEnabled = false;
    renderMenu({}, { isOpen: false });
    expect(mocks.getMe).not.toHaveBeenCalled();
  });
});

describe("ProfileMenu panel", () => {
  it("shows identity, organization and member actions only", () => {
    renderMenu();
    const menu = screen.getByRole("menu");
    expect(within(menu).getByText("jane.doe")).toBeInTheDocument();
    expect(within(menu).getByText("jane.doe@example.com")).toBeInTheDocument();
    expect(within(menu).getByText(/Acme/)).toBeInTheDocument();
    expect(within(menu).getByText("Member")).toBeInTheDocument();
    expect(
      within(menu).getByRole("menuitem", { name: "Profile" }),
    ).toHaveAttribute("href", "/user/profile");
    expect(
      within(menu).queryByRole("menuitem", { name: "Settings" }),
    ).toBeNull();
    expect(within(menu).queryByRole("menuitem", { name: /admin/i })).toBeNull();
  });

  it.each([
    ["owner", "Owner"],
    ["admin", "Admin"],
    ["viewer", "Viewer"],
  ] as const)("labels the %s role and gates admin links", (role, label) => {
    renderMenu({ role });
    const menu = screen.getByRole("menu");
    expect(within(menu).getByText(label)).toBeInTheDocument();
    const isAdmin = role === "owner" || role === "admin";
    expect(
      within(menu).queryByRole("menuitem", { name: "Settings" }) !== null,
    ).toBe(isAdmin);
    expect(menu.querySelector('a[href="/admin"]') !== null).toBe(isAdmin);
  });

  it("falls back for the organization label", () => {
    const { unmount } = renderMenu({ organizationName: null });
    expect(
      within(screen.getByRole("menu")).getByText(/org-1/),
    ).toBeInTheDocument();
    unmount();
    renderMenu({ organizationName: null, organizationId: null });
    expect(
      within(screen.getByRole("menu")).getByText(/Unassigned/i),
    ).toBeInTheDocument();
  });

  it("shows the user id when there is no email", () => {
    renderMenu({ email: null });
    expect(
      within(screen.getByRole("menu")).getByText("user-123", {
        selector: "p.truncate.text-sm",
      }),
    ).toBeInTheDocument();
  });

  it("closes on navigation and on sign out", () => {
    const { onClose, onSignOut } = renderMenu({ role: "admin" });
    fireEvent.click(screen.getByRole("menuitem", { name: "Profile" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Settings" }));
    expect(onClose).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole("menuitem", { name: /sign out/i }));
    expect(onClose).toHaveBeenCalledTimes(3);
    expect(onSignOut).toHaveBeenCalledTimes(1);
  });

  it("closes from the admin link and shows the avatar in the header", async () => {
    mocks.getMe.mockResolvedValue({
      name: "Jane",
      avatarUrl: "https://cdn.example.com/a.png",
    });
    const { onClose } = renderMenu({ role: "owner" });
    const menu = screen.getByRole("menu");
    await vi.waitFor(() =>
      expect(
        within(menu).getByRole("img", { name: "Jane" }),
      ).toBeInTheDocument(),
    );
    fireEvent.click(menu.querySelector('a[href="/admin"]')!);
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
