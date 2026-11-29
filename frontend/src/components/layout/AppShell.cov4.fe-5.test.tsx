import { fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import type { AnchorHTMLAttributes } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  listDocuments: vi.fn(),
  listChatSessions: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...props
  }: AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));
vi.mock("@/lib/analytics", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/analytics")>()),
  trackPageView: vi.fn(),
}));
vi.mock("@/lib/api/documents", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/documents")>()),
  listDocuments: (...a: unknown[]) => mocks.listDocuments(...a),
}));
vi.mock("@/lib/api/chat", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/chat")>()),
  listChatSessions: (...a: unknown[]) => mocks.listChatSessions(...a),
}));
vi.mock("@/components/layout/NotificationCenter", () => ({
  useNotificationUnreadCount: () => 0,
  NotificationCenter: ({ isOpen }: { isOpen: boolean }) =>
    isOpen ? <p>notification-panel</p> : null,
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
vi.mock("@/lib/realtime/RealtimeProvider", () => ({
  RealtimeProvider: ({ children }: { children: React.ReactNode }) => children,
}));

import { AppShell } from "@/components/layout/AppShell";
import { APP_ROUTES, type AppNavigationItem } from "@/lib/app-routes";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

const SESSION: AuthenticatedSession = {
  userId: "user-cov4",
  email: "member@example.com",
  role: "member",
  organizationId: "org-1",
  organizationName: "Org One",
  accessToken: "token",
};

const NAV: AppNavigationItem[] = APP_ROUTES.slice(0, 2).map((route) => ({
  ...route,
  isActive: false,
  hidden: false,
  disabled: false,
  disabledReason: null,
}));

function shell() {
  return (
    <AppShell
      activeRoute={APP_ROUTES[0]}
      navItems={NAV}
      session={SESSION}
      onSignOut={vi.fn()}
    >
      <p>page</p>
    </AppShell>
  );
}

beforeEach(() => {
  localStorage.clear();
  mocks.listDocuments.mockReset().mockResolvedValue({ items: [] });
  mocks.listChatSessions.mockReset().mockResolvedValue({ items: [] });
});

describe("AppShell defensive paths", () => {
  it("still searches a document that has no filename by its status", async () => {
    mocks.listDocuments.mockResolvedValue({
      items: [
        {
          document_id: "d-nameless",
          filename: null,
          file_type: "pdf",
          status: "indexed",
          updated_at: "2026-05-20T10:00:00Z",
        },
      ],
    });
    renderWithProviders(shell());
    fireEvent.keyDown(document, { key: "k", metaKey: true });
    const dialog = screen.getByRole("dialog", {
      name: "Global search and quick navigation",
    });
    fireEvent.change(
      screen.getByLabelText("Search across pages, documents, and chats"),
      { target: { value: "indexed" } },
    );
    expect(await within(dialog).findByText("indexed")).toBeInTheDocument();
    expect(
      within(dialog).getByRole("link", { name: /indexed/ }),
    ).toHaveAttribute("href", "/documents/d-nameless");
  });

  it("skips the route announcement when the live region is not in the document", async () => {
    const detached = document.createElement("div");
    const client = createTestQueryClient();
    const view = render(
      <QueryClientProvider client={client}>{shell()}</QueryClientProvider>,
      { container: detached },
    );
    await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
    expect(detached.querySelector("#a11y-announcer")?.textContent).toBe("");
    view.unmount();
  });
});
