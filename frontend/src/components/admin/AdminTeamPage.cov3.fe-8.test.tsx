import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminTeamPage } from "@/components/admin/AdminTeamPage";

const controller = vi.hoisted(() => ({
  value: {} as Record<string, unknown>,
}));

vi.mock("@/components/admin/team/useTeamController", () => ({
  useTeamController: () => controller.value,
}));

beforeEach(() => {
  controller.value = {
    t: (key: string) => key,
    state: { status: "authenticated" },
    isAdmin: true,
    membersQuery: { error: null },
  };
});

describe("AdminTeamPage gates", () => {
  it("waits for the session before deciding on access", () => {
    controller.value.state = { status: "loading" };
    controller.value.isAdmin = false;
    render(<AdminTeamPage />);
    expect(screen.getByText("loading.team")).toBeInTheDocument();
    expect(screen.queryByText("errors.forbiddenTitle")).toBeNull();
  });

  it("shows access denied when the members request is forbidden", () => {
    controller.value.membersQuery = { error: { status: 403 } };
    render(<AdminTeamPage />);
    expect(screen.getByText("errors.accessDenied")).toBeInTheDocument();
    expect(screen.getByText("errors.noPermission")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "backToDashboard" }),
    ).toHaveAttribute("href", "/dashboard");
  });
});
