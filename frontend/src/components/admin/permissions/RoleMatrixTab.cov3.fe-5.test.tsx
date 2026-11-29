import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RoleMatrixTab } from "@/components/admin/permissions/RoleMatrixTab";
import {
  formatCategory,
  groupByCategory,
  PermissionDot,
  StatusBadge,
} from "@/components/admin/permissions/permissionsShared";
import { ApiClientError } from "@/lib/api/errors";
import type { RoleMatrixResponse } from "@/lib/api/permissions";
import { StepUpCancelledError } from "@/lib/auth/step-up";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  getRoleMatrix: vi.fn(),
  updateRolePermissions: vi.fn(),
}));

vi.mock("@/lib/api/permissions", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/permissions")>();
  return {
    ...actual,
    getRoleMatrix: () => api.getRoleMatrix(),
    updateRolePermissions: (role: string, permissions: string[]) =>
      api.updateRolePermissions(role, permissions),
  };
});

const MATRIX: RoleMatrixResponse = {
  roles: [
    {
      role: "owner",
      label: "Owner",
      description: "Everything",
      is_builtin: true,
      permissions: ["team:view", "team:manage"],
      overridden_permissions: [],
    },
    {
      role: "member",
      label: "Member",
      description: "Standard access",
      is_builtin: true,
      permissions: ["team:view"],
      overridden_permissions: ["team:view"],
    },
  ],
  all_permissions: ["team:view", "team:manage"],
};

function apiError(
  status: number,
  userMessage: string,
  requestId: string | null = null,
): ApiClientError {
  return new ApiClientError({
    status,
    code: "failed",
    message: userMessage,
    details: null,
    requestId,
    userMessage,
    actionMessage: null,
    retryable: false,
  });
}

beforeEach(() => {
  api.getRoleMatrix.mockReset();
  api.updateRolePermissions.mockReset();
  api.getRoleMatrix.mockResolvedValue(MATRIX);
});

async function edit(role: "Owner" | "Member"): Promise<void> {
  await userEvent.click(
    await screen.findByRole("button", { name: `Edit ${role}` }),
  );
}

describe("RoleMatrixTab load states", () => {
  it("shows the forbidden state with the request id", async () => {
    api.getRoleMatrix.mockRejectedValue(apiError(403, "No.", "req-42"));
    renderWithProviders(<RoleMatrixTab canManage />);

    expect(
      await screen.findByText("You need roles:view permission."),
    ).toBeInTheDocument();
    expect(screen.getByText("req-42")).toBeInTheDocument();
  });

  it("shows the API message for other errors", async () => {
    api.getRoleMatrix.mockRejectedValue(apiError(500, "Matrix is down."));
    renderWithProviders(<RoleMatrixTab canManage />);

    expect(await screen.findByText("Matrix is down.")).toBeInTheDocument();
  });
});

describe("RoleMatrixTab table", () => {
  it("keys every category group of the matrix", async () => {
    const consoleError = vi.spyOn(console, "error");
    renderWithProviders(<RoleMatrixTab canManage={false} />);

    expect(await screen.findByText("team:view")).toBeInTheDocument();
    expect(
      consoleError.mock.calls.filter((call) =>
        String(call[0]).includes('unique "key"'),
      ),
    ).toEqual([]);
    consoleError.mockRestore();
  });
});

describe("RoleMatrixTab editing", () => {
  it("toggles permissions and saves the resulting set", async () => {
    api.updateRolePermissions.mockReturnValue(new Promise(() => undefined));
    renderWithProviders(<RoleMatrixTab canManage />);
    await edit("Member");
    const view = screen.getByRole("checkbox", { name: /team:view/ });
    const manage = screen.getByRole("checkbox", { name: /team:manage/ });
    expect(view).toBeChecked();
    expect(manage).not.toBeChecked();

    await userEvent.click(view);
    await userEvent.click(manage);
    expect(view).not.toBeChecked();
    expect(manage).toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));

    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
    expect(api.updateRolePermissions).toHaveBeenCalledWith("member", [
      "team:manage",
    ]);
  });

  it.each(["✕", "Cancel"])("discards the edit with %s", async (name) => {
    renderWithProviders(<RoleMatrixTab canManage />);
    await edit("Member");
    await userEvent.click(screen.getByRole("button", { name }));

    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(api.updateRolePermissions).not.toHaveBeenCalled();
  });

  it("confirms an owner change, keeps the error and lets it be cancelled", async () => {
    api.updateRolePermissions.mockRejectedValue(
      apiError(409, "Owners keep this permission."),
    );
    renderWithProviders(<RoleMatrixTab canManage />);
    await edit("Owner");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await userEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: "Confirm change",
      }),
    );

    expect(
      await screen.findByText("Owners keep this permission."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.updateRolePermissions).toHaveBeenCalledWith("owner", [
      "team:view",
      "team:manage",
    ]);

    // The previous error is repeated inside the reopened confirmation.
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    const dialog = screen.getByRole("dialog");
    expect(
      within(dialog).getByText("Owners keep this permission."),
    ).toBeInTheDocument();
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Cancel" }),
    );

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(
      screen.queryByText("Owners keep this permission."),
    ).not.toBeInTheDocument();
  });

  it("closes the editor once the confirmed owner change is saved", async () => {
    let resolve: (value: unknown) => void = () => undefined;
    api.updateRolePermissions.mockReturnValue(
      new Promise((done) => {
        resolve = done;
      }),
    );
    renderWithProviders(<RoleMatrixTab canManage />);
    await edit("Owner");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Confirm change" }),
    );
    expect(
      await within(dialog).findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
    resolve({ role: "owner", permissions: [], overridden_permissions: [] });

    await waitFor(() =>
      expect(screen.queryByRole("checkbox")).not.toBeInTheDocument(),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() => expect(api.getRoleMatrix).toHaveBeenCalledTimes(2));
  });

  it("stays in the editor without an error when step-up is cancelled", async () => {
    api.updateRolePermissions.mockRejectedValue(new StepUpCancelledError());
    renderWithProviders(<RoleMatrixTab canManage />);
    await edit("Owner");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await userEvent.click(
      screen.getByRole("button", { name: "Confirm change" }),
    );

    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(screen.getAllByRole("checkbox")).toHaveLength(2);
    expect(screen.queryByText("Step-up was cancelled")).not.toBeInTheDocument();
  });
});

describe("permissionsShared", () => {
  it("groups permissions by their category prefix", () => {
    expect(groupByCategory(["team:view", "team:manage", "chat:use"])).toEqual({
      team: ["team:view", "team:manage"],
      chat: ["chat:use"],
    });
    expect(formatCategory("api_keys")).toBe("Api Keys");
  });

  it("labels grant statuses", () => {
    renderWithProviders(
      <>
        <StatusBadge status="active" />
        <StatusBadge status="revoked" />
        <StatusBadge status="expired" />
      </>,
    );
    expect(screen.getByText("Active").className).toContain("emerald");
    expect(screen.getByText("Revoked").className).toContain("red");
    expect(screen.getByText("Expired").className).toContain("amber");
  });

  it("distinguishes missing, default and overridden permissions", () => {
    renderWithProviders(
      <>
        <PermissionDot has={false} overridden />
        <PermissionDot has overridden={false} />
        <PermissionDot has overridden />
      </>,
    );
    expect(screen.getByLabelText("Not granted")).toBeInTheDocument();
    expect(screen.getByLabelText("Granted")).toBeInTheDocument();
    expect(
      screen.getByLabelText("Granted (overridden from default)"),
    ).toBeInTheDocument();
  });
});
