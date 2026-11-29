import { onlineManager } from "@tanstack/react-query";
import { fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { WorkspaceDefaultsSection } from "@/components/settings/organization/WorkspaceDefaultsSection";
import type { OrganizationCapabilities } from "@/lib/api/organization";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({ getOrganizationSettings: vi.fn() }));

vi.mock("@/lib/api/organization", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/organization")>()),
  getOrganizationSettings: () => api.getOrganizationSettings(),
}));

afterEach(() => {
  onlineManager.setOnline(true);
});

describe("WorkspaceDefaultsSection before any settings load", () => {
  it("discards back to the built-in defaults", () => {
    onlineManager.setOnline(false);
    renderWithProviders(
      <WorkspaceDefaultsSection
        capabilities={{ settingsEnabled: true } as OrganizationCapabilities}
        isAdmin
      />,
    );
    const toggle = screen.getByRole("switch", { name: "MCP access" });
    fireEvent.click(toggle);
    expect(toggle).toBeChecked();

    fireEvent.click(screen.getByRole("button", { name: "Discard" }));

    expect(toggle).not.toBeChecked();
    expect(api.getOrganizationSettings).not.toHaveBeenCalled();
  });
});
