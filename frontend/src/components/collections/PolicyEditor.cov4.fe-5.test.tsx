import { onlineManager } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PolicyEditor } from "@/components/collections/PolicyEditor";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

const mockApi = vi.hoisted(() => ({
  getCollectionPolicy: vi.fn(),
  updateCollectionPolicy: vi.fn(),
  listTeamMembers: vi.fn(),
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
  getTeamCapabilities: () => ({ listMembersEnabled: true }),
  listTeamMembers: (...args: unknown[]) => mockApi.listTeamMembers(...args),
}));

const WARNING = /Restricting Engineering will remove access/;

/** Offline, the policy query is paused: not loading, not failed, no data. */
async function restrictWhileOffline() {
  onlineManager.setOnline(false);
  renderWithProviders(
    <PolicyEditor collectionId="col-1" collectionName="Engineering" />,
    { queryClient: createTestQueryClient() },
  );
  const select = screen.getByRole("combobox") as HTMLSelectElement;
  expect(select.value).toBe("org_wide");
  await userEvent.selectOptions(select, "admin_only");
  expect(screen.getByText(WARNING)).toBeInTheDocument();
  return select;
}

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  onlineManager.setOnline(true);
});

describe("PolicyEditor before the policy has loaded", () => {
  it("warns about restricting and drops the pending edit on discard", async () => {
    await restrictWhileOffline();
    await userEvent.click(screen.getByRole("button", { name: "Discard" }));
    expect(screen.queryByText(WARNING)).toBeNull();
    expect(screen.queryByRole("button", { name: "Save policy" })).toBeNull();
    expect(mockApi.updateCollectionPolicy).not.toHaveBeenCalled();
  });

  it("restores the default mode on discard", async () => {
    const select = await restrictWhileOffline();
    await userEvent.click(screen.getByRole("button", { name: "Discard" }));
    expect(select.value).toBe("org_wide");
  });
});
