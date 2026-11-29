import { fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { HelpCenterDrawer } from "@/components/help/HelpCenterDrawer";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { renderWithProviders } from "@/test/render";

const SESSION: AuthenticatedSession = {
  userId: "user-1",
  email: "jane@example.com",
  role: "member",
  organizationId: "org-12345678-rest",
  organizationName: "Org",
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("HelpCenterDrawer without a navigator", () => {
  it("leaves the browser out of the diagnostic text", () => {
    renderWithProviders(
      <HelpCenterDrawer
        isOpen
        onClose={vi.fn()}
        onOpenShortcuts={vi.fn()}
        session={SESSION}
      />,
    );
    vi.stubGlobal("navigator", undefined);

    fireEvent.click(
      screen.getByLabelText("Include diagnostic info with support request"),
    );

    expect(
      screen.getByText("org:org-1234… role:member ua:—"),
    ).toBeInTheDocument();
  });
});
