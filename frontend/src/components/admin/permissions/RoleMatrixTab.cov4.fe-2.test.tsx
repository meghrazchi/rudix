import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { RoleMatrixTab } from "@/components/admin/permissions/RoleMatrixTab";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/api/permissions", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/permissions")>();
  return {
    ...actual,
    getRoleMatrix: () => Promise.resolve({}),
    updateRolePermissions: vi.fn(),
  };
});

describe("RoleMatrixTab malformed matrix", () => {
  it("renders an empty matrix when roles and permissions are missing", async () => {
    renderWithProviders(<RoleMatrixTab canManage />);

    expect(
      await screen.findByText("Edit role permissions"),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("columnheader")).toHaveLength(1);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
