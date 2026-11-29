// @vitest-environment node
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToString } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/components/layout/NotificationCenter", () => ({
  useNotificationUnreadCount: () => 0,
  NotificationCenter: () => null,
}));
vi.mock("@/components/admin/ServiceStatusBanner", () => ({
  ServiceStatusBanner: () => null,
}));
vi.mock("@/components/workspace/WorkspaceSwitcherCard", () => ({
  WorkspaceSwitcherCard: () => <p>workspace-card</p>,
}));
vi.mock("@/lib/realtime/RealtimeProvider", () => ({
  RealtimeProvider: ({ children }: { children: React.ReactNode }) => children,
}));

import { AppShell } from "@/components/layout/AppShell";
import { APP_ROUTES } from "@/lib/app-routes";

describe("AppShell server render", () => {
  it("renders the sidebar expanded without reading browser storage", () => {
    expect(typeof window).toBe("undefined");
    const html = renderToString(
      <QueryClientProvider client={new QueryClient()}>
        <AppShell
          activeRoute={APP_ROUTES[0]}
          navItems={[]}
          session={{
            userId: "user-ssr",
            email: "member@example.com",
            role: "member",
            organizationId: "org-1",
            organizationName: "Org One",
            accessToken: "token",
          }}
          onSignOut={() => undefined}
        >
          <p>server page</p>
        </AppShell>
      </QueryClientProvider>,
    );
    expect(html).toContain("server page");
    expect(html).toContain("Collapse sidebar");
    expect(html).toContain("workspace-card");
  });
});
