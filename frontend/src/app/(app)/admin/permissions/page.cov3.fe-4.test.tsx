import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import AdminPermissionsRoutePage from "./page";

vi.mock("@/components/admin/AdminPermissionsPage", () => ({
  AdminPermissionsPage: () => <h1>permissions-screen</h1>,
}));

describe("admin permissions route", () => {
  it("renders the permissions screen", () => {
    render(<AdminPermissionsRoutePage />);

    expect(
      screen.getByRole("heading", { name: "permissions-screen" }),
    ).toBeInTheDocument();
  });
});
