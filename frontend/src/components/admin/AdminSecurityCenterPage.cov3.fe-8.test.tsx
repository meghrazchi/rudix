import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminSecurityCenterPage } from "@/components/admin/AdminSecurityCenterPage";

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "a",
        email: "a@x.com",
        role: "admin",
        organizationId: "org-1",
        organizationName: "Org",
      },
    },
  }),
}));
vi.mock("@/lib/api/security", () => ({
  getSecurityCapabilities: () => ({
    sessionsEnabled: true,
    loginPolicyEnabled: false,
    postureEnabled: false,
  }),
  getLoginPolicy: vi.fn(),
  getSecurityPosture: vi.fn(),
  getSessions: vi.fn(async () => null),
}));
vi.mock("@/lib/api/organization", () => ({
  getOrganizationCapabilities: () => ({
    settingsEnabled: false,
    profileEnabled: false,
  }),
  getOrganizationSettings: vi.fn(),
  getOrganizationProfile: vi.fn(),
}));
vi.mock("@/lib/api/team", () => ({
  getTeamCapabilities: () => ({ listMembersEnabled: false }),
  listTeamMembers: vi.fn(),
}));
vi.mock("@/lib/api/admin-usage", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/admin-usage")>()),
  listAuditLogs: vi.fn(async () => null),
}));

describe("AdminSecurityCenterPage empty telemetry", () => {
  it("counts zero sessions and events when the endpoints return nothing", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminSecurityCenterPage />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("0 active sessions")).toBeInTheDocument();
    expect(await screen.findByText("0 events, 0 failures")).toBeInTheDocument();
  });
});
