import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import AdminAuditPage from "@/app/(app)/admin/audit/page";
import AdminUsageRoutePage from "@/app/(app)/admin/usage/page";

vi.mock("@/components/admin/AdminAuditLogsPage", () => ({
  AdminAuditLogsPage: () => <h1>audit logs page</h1>,
}));
vi.mock("@/components/admin/AdminUsagePage", () => ({
  AdminUsagePage: () => <h1>usage page</h1>,
}));

describe("admin route pages", () => {
  it("mounts the audit log page on /admin/audit", () => {
    render(<AdminAuditPage />);
    expect(
      screen.getByRole("heading", { name: "audit logs page" }),
    ).toBeInTheDocument();
  });

  it("mounts the usage page on /admin/usage", () => {
    render(<AdminUsageRoutePage />);
    expect(
      screen.getByRole("heading", { name: "usage page" }),
    ).toBeInTheDocument();
  });
});
