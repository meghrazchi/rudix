import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AppShell } from "@/components/layout/AppShell";
import { APP_ROUTES } from "@/lib/app-routes";
import { createTestQueryClient } from "@/test/render";

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/components/onboarding/OnboardingChecklist", () => ({
  OnboardingChecklist: () => null,
}));
vi.mock("@/components/admin/ServiceStatusBanner", () => ({
  ServiceStatusBanner: () => null,
}));
vi.mock("@/components/workspace/WorkspaceSwitcherCard", () => ({
  WorkspaceSwitcherCard: () => null,
}));
vi.mock("@/lib/api/notifications", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/notifications")>()),
  getUnreadCount: async () => ({ unread_count: 0 }),
  listNotifications: async () => ({
    items: [],
    total: 0,
    limit: 20,
    offset: 0,
    unread_count: 0,
  }),
}));

describe("AppShell notification bell", () => {
  it("closes the open panel when the bell is clicked again", async () => {
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <AppShell
          activeRoute={APP_ROUTES[0]}
          navItems={[]}
          session={{
            userId: "user-bell",
            email: "member@example.com",
            role: "member",
            organizationId: "org-1",
            organizationName: "Org One",
            accessToken: "token",
          }}
          onSignOut={() => undefined}
        >
          <p>page</p>
        </AppShell>
      </QueryClientProvider>,
    );
    const bell = screen.getByRole("button", { name: "Notifications" });
    await userEvent.click(bell);
    expect(bell).toHaveAttribute("aria-expanded", "true");
    await userEvent.click(bell);
    expect(bell).toHaveAttribute("aria-expanded", "false");
  });
});
