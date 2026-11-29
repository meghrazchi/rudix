import { act, fireEvent, screen } from "@testing-library/react";
import { createRef } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/profile", () => ({
  getMe: vi.fn(),
  getProfileCapabilities: () => ({ meEnabled: false }),
}));

import { ContextualHelpLink } from "@/components/help/ContextualHelpLink";
import { HelpCenterDrawer } from "@/components/help/HelpCenterDrawer";
import { KeyboardShortcutsModal } from "@/components/help/KeyboardShortcutsModal";
import { ProfileMenu } from "@/components/layout/ProfileMenu";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { HelpCenterContext } from "@/lib/help-center-context";
import { renderWithProviders } from "@/test/render";

const SESSION: AuthenticatedSession = {
  userId: "user-1",
  email: "jane@example.com",
  role: "member",
  organizationId: null,
  organizationName: null,
};

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function setClipboard(writeText: (text: string) => Promise<void>) {
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText },
    configurable: true,
  });
}

function openDiagnostics() {
  renderWithProviders(
    <HelpCenterDrawer
      isOpen
      onClose={vi.fn()}
      onOpenShortcuts={vi.fn()}
      session={SESSION}
    />,
  );
  fireEvent.click(
    screen.getByLabelText("Include diagnostic info with support request"),
  );
}

describe("HelpCenterDrawer diagnostics", () => {
  it("copies the diagnostic text and resets the label", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    setClipboard(writeText);
    openDiagnostics();
    vi.useFakeTimers();
    await act(async () => {
      fireEvent.click(
        screen.getByRole("button", { name: "Copy diagnostic info" }),
      );
    });
    expect(writeText).toHaveBeenCalledWith(
      `org:… role:member ua:${navigator.userAgent.slice(0, 80)}`,
    );
    expect(screen.getByRole("button", { name: "Copied!" })).toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(
      screen.getByRole("button", { name: "Copy diagnostic info" }),
    ).toBeInTheDocument();
  });

  it("keeps the copy label when the clipboard is unavailable", async () => {
    const writeText = vi.fn().mockRejectedValue(new Error("denied"));
    setClipboard(writeText);
    openDiagnostics();
    await act(async () => {
      fireEvent.click(
        screen.getByRole("button", { name: "Copy diagnostic info" }),
      );
    });
    expect(writeText).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: "Copied!" })).toBeNull();
  });
});

describe("KeyboardShortcutsModal platform keys", () => {
  it.each([
    ["MacIntel", "⌘", "Ctrl"],
    ["Win32", "Ctrl", "⌘"],
  ])("shows the modifier for %s", (platform, shown, hidden) => {
    vi.spyOn(window.navigator, "platform", "get").mockReturnValue(platform);
    renderWithProviders(<KeyboardShortcutsModal isOpen onClose={vi.fn()} />);
    expect(screen.getAllByText(shown)).toHaveLength(2);
    expect(screen.queryByText(hidden)).toBeNull();
  });
});

describe("ContextualHelpLink", () => {
  it("opens the help center on its topic", () => {
    const openHelpCenter = vi.fn();
    renderWithProviders(
      <HelpCenterContext.Provider
        value={{ openHelpCenter, openKeyboardShortcuts: vi.fn() }}
      >
        <ContextualHelpLink topic="billing" className="ml-2" />
      </HelpCenterContext.Provider>,
    );
    const link = screen.getByRole("button", {
      name: "Open help for this topic",
    });
    expect(link).toHaveClass("ml-2");
    fireEvent.click(link);
    expect(openHelpCenter).toHaveBeenCalledWith("billing");
  });
});

describe("ProfileMenu role labels", () => {
  it.each([
    ["reviewer", "Reviewer"],
    ["developer", "Developer"],
    ["security_admin", "Security Admin"],
    ["billing_admin", "Billing Admin"],
  ] as const)("labels the %s role without admin links", (role, label) => {
    renderWithProviders(
      <ProfileMenu
        session={{ ...SESSION, role }}
        isOpen
        onToggle={vi.fn()}
        onClose={vi.fn()}
        onSignOut={vi.fn()}
        menuRef={createRef<HTMLDivElement>()}
      />,
    );
    expect(screen.getByText(label)).toBeInTheDocument();
    expect(
      screen.queryByRole("menuitem", { name: "Admin Console" }),
    ).toBeNull();
  });
});
