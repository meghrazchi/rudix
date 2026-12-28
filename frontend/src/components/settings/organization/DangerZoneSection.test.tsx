import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DangerZoneSection } from "@/components/settings/organization/DangerZoneSection";
import type { OrganizationCapabilities } from "@/lib/api/organization";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  archive: vi.fn(),
  remove: vi.fn(),
  request: vi.fn(),
  transfer: vi.fn(),
  people: vi.fn(),
}));
vi.mock("@/lib/api/organization", () => ({
  archiveOrganization: () => m.archive(),
  deleteOrganization: () => m.remove(),
  exportOrganizationData: () => m.request(),
  transferOwnership: (id: string) => m.transfer(id),
}));
vi.mock("@/lib/api/access-debugger", () => ({
  searchOrgUsers: () => m.people(),
}));

const ALL: OrganizationCapabilities = {
  profileEnabled: false,
  settingsEnabled: false,
  ingestionEnabled: false,
  transferOwnershipEnabled: true,
  archiveEnabled: true,
  exportEnabled: true,
  deleteEnabled: true,
};
const show = (
  capabilities = ALL,
  session: { organizationName?: string | null } | null = {
    organizationName: "Acme",
  },
) =>
  renderWithProviders(
    <DangerZoneSection capabilities={capabilities} session={session} />,
  );
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const dialog = () => within(screen.getByRole("dialog"));
const confirm = (name: string) =>
  fireEvent.click(dialog().getByRole("button", { name }));
const typeName = (value: string) =>
  fireEvent.change(dialog().getByRole("textbox"), { target: { value } });

beforeEach(() => {
  vi.resetAllMocks();
  m.people.mockResolvedValue({
    items: [
      {
        user_id: "u2",
        email: "bo@acme.com",
        display_name: "Bo",
        role: "admin",
      },
    ],
  });
});

describe("DangerZoneSection", () => {
  it("shows only what the installation offers", () => {
    const { unmount } = show({ ...ALL, deleteEnabled: false });
    expect(screen.queryByText("Delete the organization")).toBeNull();
    expect(screen.getByRole("button", { name: "Archive" })).toBeVisible();
    unmount();
    show({
      ...ALL,
      transferOwnershipEnabled: false,
      archiveEnabled: false,
      exportEnabled: false,
      deleteEnabled: false,
    });
    expect(screen.getByText(/does not offer these/)).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("deletes only after the name is typed, and shows a failure", async () => {
    show();
    press("Delete organization");
    expect(dialog().getByText(/nothing can be restored/)).toBeInTheDocument();
    const button = dialog().getByRole("button", {
      name: "Delete organization",
    });
    expect(button).toBeDisabled();
    typeName("Acm");
    expect(button).toBeDisabled();
    typeName("Acme");
    m.remove.mockRejectedValueOnce(apiError(500, "Not deleted"));
    fireEvent.click(button);
    expect(await dialog().findByText("Not deleted")).toBeInTheDocument();
    m.remove.mockResolvedValue(undefined);
    fireEvent.click(button);
    expect(await screen.findByText("Deletion has started.")).toBeVisible();
  });

  it("hands over ownership to a chosen person", async () => {
    m.transfer.mockResolvedValue(undefined);
    show();
    expect(screen.getByRole("button", { name: "Hand over" })).toBeDisabled();
    fireEvent.focus(screen.getByRole("combobox"));
    fireEvent.mouseDown(await screen.findByRole("option", { name: /Bo/ }));
    press("Hand over");
    expect(screen.getByRole("dialog")).toHaveAccessibleName(
      "Hand over Acme to bo@acme.com?",
    );
    expect(dialog().getByText(/lose the owner rights/)).toBeInTheDocument();
    typeName("Acme");
    confirm("Hand over");
    expect(
      await screen.findByText("Ownership was handed over."),
    ).toBeInTheDocument();
    expect(m.transfer).toHaveBeenCalledWith("u2");
    expect(screen.getByRole("button", { name: "Hand over" })).toBeDisabled();
  });

  it("archives after asking, also without a known name", async () => {
    m.archive.mockResolvedValue(undefined);
    show(ALL, null);
    press("Archive");
    expect(screen.getByRole("dialog")).toHaveAccessibleName(
      "Archive organization?",
    );
    confirm("Cancel");
    expect(m.archive).not.toHaveBeenCalled();
    press("Archive");
    confirm("Archive");
    expect(
      await screen.findByText("The organization is archived."),
    ).toBeInTheDocument();
  });

  it("requests the data and offers a ready file", async () => {
    m.request.mockResolvedValueOnce({ download_url: null });
    show();
    press("Request data");
    confirm("Request data");
    expect(await screen.findByText(/You get a message/)).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
    m.request.mockResolvedValue({ download_url: "https://files.test/x" });
    press("Request data");
    confirm("Request data");
    expect(await screen.findByText("The file is ready.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Download" })).toHaveAttribute(
      "href",
      "https://files.test/x",
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});
