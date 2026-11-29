import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import AdminFailedJobsRoutePage from "./page";

vi.mock("@/components/admin/AdminFailedJobsPage", () => ({
  AdminFailedJobsPage: () => <p>failed jobs screen</p>,
}));

describe("admin failed jobs route", () => {
  it("renders the failed jobs screen", () => {
    render(<AdminFailedJobsRoutePage />);
    expect(screen.getByText("failed jobs screen")).toBeInTheDocument();
  });
});
