import { onlineManager } from "@tanstack/react-query";
import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  getOrganizationProfile: vi.fn(),
  updateOrganizationProfile: vi.fn(),
}));

vi.mock("@/lib/api/organization", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/organization")>()),
  getOrganizationProfile: () => api.getOrganizationProfile(),
  updateOrganizationProfile: (...a: unknown[]) =>
    api.updateOrganizationProfile(...a),
}));

import { OrgProfileSection } from "@/components/settings/organization/OrgProfileSection";
import type {
  OrganizationCapabilities,
  OrganizationProfile,
} from "@/lib/api/organization";
import { renderWithProviders } from "@/test/render";

const CAPABILITIES: OrganizationCapabilities = {
  profileEnabled: true,
  settingsEnabled: true,
  ingestionEnabled: true,
  transferOwnershipEnabled: false,
  archiveEnabled: false,
  exportEnabled: false,
  deleteEnabled: false,
};

const PROFILE: OrganizationProfile = {
  id: "org-1",
  name: "Acme",
  slug: "acme",
  primary_domain: null,
  domain_allowlist: [],
  support_email: null,
  description: null,
  created_at: null,
  plan: null,
};

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  api.getOrganizationProfile.mockResolvedValue(PROFILE);
});

afterEach(() => {
  onlineManager.setOnline(true);
});

function renderProfile() {
  return renderWithProviders(
    <OrgProfileSection
      capabilities={CAPABILITIES}
      isAdmin
      session={{ organizationId: "org-1", organizationName: "Acme" }}
      billingHref="/settings?tab=billing"
    />,
  );
}

const save = () =>
  screen.getByRole("button", { name: "Save organization profile" });

describe("OrgProfileSection form states", () => {
  it("discards to the session values when the profile never loaded", () => {
    // An offline query is paused: neither loading nor failed, with no data.
    onlineManager.setOnline(false);
    renderProfile();
    const name = screen.getByLabelText("Name");
    fireEvent.change(name, { target: { value: "Renamed" } });

    fireEvent.click(screen.getByRole("button", { name: "Discard" }));

    expect(name).toHaveValue("Acme");
    expect(api.getOrganizationProfile).not.toHaveBeenCalled();
  });

  it("explains a missing name and does not save", async () => {
    renderProfile();
    await screen.findByDisplayValue("acme");
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "" } });

    await act(async () => {
      fireEvent.click(save());
    });

    expect(
      await screen.findByText("Organization name is required."),
    ).toBeInTheDocument();
    expect(api.updateOrganizationProfile).not.toHaveBeenCalled();
  });

  it("shows a pending label while saving", async () => {
    api.updateOrganizationProfile.mockReturnValue(new Promise(() => {}));
    renderProfile();
    await screen.findByDisplayValue("acme");

    fireEvent.click(save());

    expect(await screen.findByText("Saving…")).toBeDisabled();
  });
});
