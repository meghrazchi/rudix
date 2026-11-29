import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import AdminStatusRoutePage from "./page";

vi.mock("@/components/admin/AdminStatusPage", () => ({
  AdminStatusPage: () => <div data-testid="admin-status" />,
}));

describe("admin status route", () => {
  it("renders the admin status page", () => {
    render(<AdminStatusRoutePage />);

    expect(screen.getByTestId("admin-status")).toBeInTheDocument();
  });
});
