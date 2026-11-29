import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import type { AnchorHTMLAttributes } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  pathname: "/dashboard" as string | null,
  unread: 0,
  onboardingDismissed: false,
  trackPageView: vi.fn(),
  clearAuthSensitiveQueryState: vi.fn(),
  listDocuments: vi.fn(),
  listChatSessions: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => mocks.pathname,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    onClick,
    ...props
  }: AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a
      href={href}
      {...props}
      onClick={(event) => {
        event.preventDefault();
        onClick?.(event);
      }}
    >
      {children}
    </a>
  ),
}));
vi.mock("@/lib/analytics", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/analytics")>()),
  trackPageView: (...a: unknown[]) => mocks.trackPageView(...a),
}));
vi.mock("@/lib/api/query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/query")>()),
  clearAuthSensitiveQueryState: () => mocks.clearAuthSensitiveQueryState(),
}));
vi.mock("@/lib/api/documents", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/documents")>()),
  listDocuments: (...a: unknown[]) => mocks.listDocuments(...a),
}));
vi.mock("@/lib/api/chat", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/chat")>()),
  listChatSessions: (...a: unknown[]) => mocks.listChatSessions(...a),
}));
vi.mock("@/lib/onboarding", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/onboarding")>();
  return {
    ...actual,
    readOnboardingState: () => ({
      ...actual.createDefaultOnboardingState(),
      dismissed: mocks.onboardingDismissed,
    }),
  };
});
vi.mock("@/components/layout/NotificationCenter", () => ({
  useNotificationUnreadCount: () => mocks.unread,
  NotificationCenter: ({
    isOpen,
    onNavigate,
  }: {
    isOpen: boolean;
    onNavigate: () => void;
  }) =>
    isOpen ? (
      <button type="button" onClick={onNavigate}>
        notification-panel
      </button>
    ) : null,
}));
vi.mock("@/components/onboarding/OnboardingChecklist", () => ({
  OnboardingChecklist: ({ onDismiss }: { onDismiss: () => void }) => (
    <button type="button" onClick={onDismiss}>
      dismiss-checklist
    </button>
  ),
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
import { getApiErrorMessage, normalizeApiError } from "@/lib/api/errors";
import {
  APP_ROUTES,
  type AppNavigationItem,
  type AppRouteMeta,
} from "@/lib/app-routes";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { renderWithProviders } from "@/test/render";

const SESSION: AuthenticatedSession = {
  userId: "user-cov3",
  email: "member@example.com",
  role: "member",
  organizationId: "org-1",
  organizationName: "Org One",
  accessToken: "token",
};

function navItem(
  key: AppNavigationItem["key"],
  over: Partial<AppNavigationItem> = {},
): AppNavigationItem {
  const route = APP_ROUTES.find((item) => item.key === key) ?? APP_ROUTES[0];
  return {
    ...route,
    key,
    isActive: false,
    hidden: false,
    disabled: false,
    disabledReason: null,
    ...over,
  };
}

const NAV = [
  navItem("dashboard", { isActive: true }),
  navItem("documents"),
  navItem("chat"),
];

const UNKNOWN_ROUTE: AppRouteMeta = {
  ...APP_ROUTES[0],
  key: "mystery" as never,
  label: "Mystery Page",
};

function routeFor(key: string): AppRouteMeta {
  return APP_ROUTES.find((route) => route.key === key) ?? UNKNOWN_ROUTE;
}

function shell(
  over: {
    activeRoute?: AppRouteMeta;
    navItems?: AppNavigationItem[];
    session?: AuthenticatedSession;
  } = {},
) {
  return (
    <AppShell
      activeRoute={over.activeRoute ?? routeFor("dashboard")}
      navItems={over.navItems ?? NAV}
      session={over.session ?? SESSION}
      onSignOut={vi.fn()}
    >
      <textarea aria-label="page notes" />
    </AppShell>
  );
}

function doc(id: string, filename: string, status: string) {
  return {
    document_id: id,
    filename,
    file_type: "pdf",
    status,
    updated_at: "2026-05-20T10:00:00Z",
  };
}

function chat(id: string, title: string | null) {
  return {
    session_id: id,
    title,
    message_count: 2,
    updated_at: "2026-05-20T10:00:00Z",
  };
}

function openSearch() {
  fireEvent.keyDown(document, { key: "k", metaKey: true });
  return screen.getByRole("dialog", {
    name: "Global search and quick navigation",
  });
}

function search(value: string) {
  fireEvent.change(
    screen.getByLabelText("Search across pages, documents, and chats"),
    { target: { value } },
  );
}

const searchDialog = () =>
  screen.queryByRole("dialog", { name: "Global search and quick navigation" });

beforeEach(() => {
  localStorage.clear();
  mocks.pathname = "/dashboard";
  mocks.unread = 0;
  mocks.onboardingDismissed = false;
  mocks.trackPageView.mockReset();
  mocks.clearAuthSensitiveQueryState.mockReset();
  mocks.listDocuments.mockReset().mockResolvedValue({ items: [] });
  mocks.listChatSessions.mockReset().mockResolvedValue({ items: [] });
});

describe("AppShell navigation", () => {
  it.each([
    ["insufficient_role", "Insufficient role"],
    ["insufficient_permission", "Insufficient permission"],
    ["unauthenticated", "Authentication required"],
    [null, "Unavailable"],
  ] as const)("explains a disabled item (%s)", (reason, text) => {
    renderWithProviders(
      shell({
        navItems: [
          navItem("documents", { disabled: true, disabledReason: reason }),
          navItem("chat", { hidden: true }),
        ],
      }),
    );
    const item = screen.getByRole("link", { name: `Documents — ${text}` });
    expect(item).toHaveAttribute("aria-disabled", "true");
    expect(item).toHaveAttribute("title", text);
    expect(screen.queryByRole("link", { name: "Chat" })).toBeNull();
  });

  it("collapses the sidebar, persists it and expands again", () => {
    renderWithProviders(
      shell({
        navItems: [
          ...NAV,
          navItem("settings", {
            disabled: true,
            disabledReason: "insufficient_role",
          }),
        ],
      }),
    );
    expect(screen.getByText("workspace-card")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(localStorage.getItem("sidebar_collapsed")).toBe("true");
    expect(screen.queryByText("workspace-card")).toBeNull();
    expect(screen.getByTitle("Documents").textContent).toBe("");
    expect(screen.getByTitle("Dashboard")).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(
      screen.getByRole("link", { name: "Settings — Insufficient role" })
        .textContent,
    ).toBe("");

    fireEvent.click(screen.getByRole("button", { name: "Expand sidebar" }));
    expect(localStorage.getItem("sidebar_collapsed")).toBe("false");
    expect(screen.getByText("workspace-card")).toBeInTheDocument();
  });

  it("starts collapsed from the stored preference", () => {
    localStorage.setItem("sidebar_collapsed", "true");
    renderWithProviders(shell());
    expect(
      screen.getByRole("button", { name: "Expand sidebar" }),
    ).toBeInTheDocument();
  });

  it("falls back to route labels for an unknown route key", async () => {
    renderWithProviders(
      shell({
        activeRoute: UNKNOWN_ROUTE,
        navItems: [
          navItem("mystery" as never, {
            label: "Mystery Page",
            description: "Mystery description",
          }),
        ],
      }),
    );
    expect(
      screen.getByRole("heading", { name: "Mystery Page" }),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(document.getElementById("a11y-announcer")).toHaveTextContent(
        "Navigated to Mystery Page",
      ),
    );
    expect(mocks.trackPageView).toHaveBeenCalledWith(
      expect.objectContaining({ featureArea: "dashboard" }),
    );
    const dialog = openSearch();
    search("mystery description");
    expect(
      await within(dialog).findByRole("link", { name: /Mystery Page/ }),
    ).toHaveTextContent("Mystery description");
  });

  it.each([
    ["chat", "chat"],
    ["agent-workspace", "chat"],
    ["evaluations", "evaluations"],
    ["connectors", "connectors"],
    ["settings", "settings"],
    ["user-profile", "settings"],
    ["admin", "settings"],
    ["documents", "documents"],
    ["collections", "documents"],
    ["graph", "documents"],
    ["pipeline", "dashboard"],
  ])("tracks %s page views under %s", (key, area) => {
    renderWithProviders(shell({ activeRoute: routeFor(key) }));
    expect(mocks.trackPageView).toHaveBeenCalledWith({
      pageKey: key,
      route: "/dashboard",
      surface: "app",
      featureArea: area,
    });
  });

  it("uses the route href when there is no pathname", () => {
    mocks.pathname = null;
    renderWithProviders(shell({ activeRoute: routeFor("documents") }));
    expect(mocks.trackPageView).toHaveBeenCalledWith(
      expect.objectContaining({ route: routeFor("documents").href }),
    );
  });

  it("clears cached data only when the organization changes", () => {
    const view = renderWithProviders(shell());
    view.rerender(shell({ session: { ...SESSION, email: "x@example.com" } }));
    expect(mocks.clearAuthSensitiveQueryState).not.toHaveBeenCalled();
    view.rerender(shell({ session: { ...SESSION, organizationId: "org-2" } }));
    expect(mocks.clearAuthSensitiveQueryState).toHaveBeenCalledTimes(1);
  });

  it("closes the mobile drawer from a link or backdrop but not from inside", () => {
    renderWithProviders(shell());
    const open = () =>
      fireEvent.click(
        screen.getByRole("button", { name: "Open navigation menu" }),
      );
    const drawer = () =>
      screen.queryByRole("dialog", { name: "Navigation menu" });

    open();
    fireEvent.click(drawer() as HTMLElement);
    expect(drawer()).not.toBeNull();
    fireEvent.click(
      within(drawer() as HTMLElement).getByRole("link", { name: "Documents" }),
    );
    expect(drawer()).toBeNull();

    open();
    fireEvent.click((drawer() as HTMLElement).parentElement as HTMLElement);
    expect(drawer()).toBeNull();
  });
});

describe("AppShell command menu", () => {
  it("shows a loading message while results load", () => {
    mocks.listDocuments.mockReturnValue(new Promise(() => undefined));
    renderWithProviders(shell());
    const dialog = openSearch();
    expect(
      within(dialog).getByText("Loading search results..."),
    ).toBeInTheDocument();
  });

  it.each(["listDocuments", "listChatSessions"] as const)(
    "shows the %s error and retries both queries",
    async (method) => {
      const error = normalizeApiError({ status: 500, payload: {} });
      mocks[method].mockRejectedValue(error);
      renderWithProviders(shell());
      const dialog = openSearch();
      expect(
        await within(dialog).findByText(
          getApiErrorMessage(error),
          {},
          { timeout: 3000 },
        ),
      ).toBeInTheDocument();
      fireEvent.click(within(dialog).getByRole("button", { name: "Retry" }));
      await waitFor(() => {
        expect(mocks.listDocuments).toHaveBeenCalledTimes(2);
        expect(mocks.listChatSessions).toHaveBeenCalledTimes(2);
      });
    },
  );

  it("labels sections by query and styles document statuses", async () => {
    mocks.listDocuments.mockResolvedValue({
      items: [
        doc("d1", "zeta-ok.pdf", "indexed"),
        doc("d2", "zeta-bad.pdf", "failed"),
        doc("d3", "zeta-gone.pdf", "deleted"),
        doc("d4", "zeta-going.pdf", "deleting"),
        doc("d5", "zeta-wait.pdf", "processing"),
      ],
    });
    mocks.listChatSessions.mockResolvedValue({
      items: [
        chat("s1", "zeta questions"),
        chat("s2", null),
        chat("s3", "   "),
      ],
    });
    renderWithProviders(shell());
    const dialog = openSearch();
    expect(await within(dialog).findByText("Recent documents")).toBeVisible();
    expect(within(dialog).getByText("indexed")).toHaveClass("bg-emerald-100");
    expect(within(dialog).getByText("failed")).toHaveClass("bg-rose-100");
    expect(within(dialog).getByText("deleted")).toHaveClass("bg-rose-100");
    expect(within(dialog).getByText("deleting")).toHaveClass("bg-fuchsia-100");
    expect(within(dialog).getByText("processing")).toHaveClass("bg-amber-100");
    expect(within(dialog).getAllByText("Untitled session")).toHaveLength(2);

    search("zeta");
    expect(document.getElementById("cmd-section-nav")).toBeNull();
    expect(document.getElementById("cmd-section-docs")).toHaveTextContent(
      "Documents",
    );
    expect(document.getElementById("cmd-section-chat")).toHaveTextContent(
      "Recent chats",
    );
    search("untitled");
    expect(within(dialog).getAllByText("Untitled session")).toHaveLength(2);
    expect(within(dialog).queryByText("zeta questions")).toBeNull();
  });

  it("filters by status only for a single status-like token", async () => {
    renderWithProviders(shell());
    openSearch();
    search("fail");
    await waitFor(() =>
      expect(mocks.listDocuments).toHaveBeenLastCalledWith(
        expect.objectContaining({ status: "failed" }),
      ),
    );
    search("failed report");
    await waitFor(() =>
      expect(mocks.listDocuments).toHaveBeenLastCalledWith(
        expect.objectContaining({ status: undefined }),
      ),
    );
  });

  it("distinguishes an empty workspace from an unmatched query", async () => {
    renderWithProviders(shell({ navItems: [] }));
    const dialog = openSearch();
    expect(
      await within(dialog).findByText(/^No recent documents or chats yet/),
    ).toBeInTheDocument();
    search("nothing");
    expect(
      await within(dialog).findByText(/^No matching results/),
    ).toBeInTheDocument();
  });

  it("closes from inside controls, results and the backdrop", async () => {
    mocks.listDocuments.mockResolvedValue({
      items: [doc("d1", "plan.pdf", "indexed")],
    });
    mocks.listChatSessions.mockResolvedValue({
      items: [chat("s1", "Planning")],
    });
    renderWithProviders(shell());

    let dialog = openSearch();
    fireEvent.click(dialog);
    expect(searchDialog()).not.toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Esc" }));
    expect(searchDialog()).toBeNull();

    for (const name of [/^Dashboard/, /plan\.pdf/, /Planning/]) {
      dialog = openSearch();
      fireEvent.click(await within(dialog).findByRole("link", { name }));
      expect(searchDialog()).toBeNull();
    }

    dialog = openSearch();
    fireEvent.click(dialog.parentElement as HTMLElement);
    expect(searchDialog()).toBeNull();
  });

  it("ignores other keys and already handled shortcuts", () => {
    renderWithProviders(shell());
    fireEvent.keyDown(document, { key: "j", ctrlKey: true });
    fireEvent.keyDown(document, { key: "k" });
    for (const init of [{ key: "k", ctrlKey: true }, { key: "?" }]) {
      const event = new KeyboardEvent("keydown", {
        ...init,
        bubbles: true,
        cancelable: true,
      });
      event.preventDefault();
      fireEvent(document, event);
    }
    fireEvent.keyDown(screen.getByLabelText("page notes"), { key: "?" });
    fireEvent.keyDown(document, { key: "?", ctrlKey: true });
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("AppShell top bar", () => {
  it.each([
    [3, "3"],
    [120, "99+"],
  ])("shows %i unread notifications as %s", (count, badge) => {
    mocks.unread = count;
    renderWithProviders(shell());
    expect(
      screen.getByRole("button", { name: `${count} unread notifications` }),
    ).toHaveTextContent(badge);
  });

  it("toggles menus and closes them on navigation, Escape or outside press", () => {
    renderWithProviders(shell());
    const bell = screen.getByRole("button", { name: "Notifications" });
    const panel = () => screen.queryByText("notification-panel");

    fireEvent.click(bell);
    fireEvent.pointerDown(panel() as HTMLElement);
    expect(panel()).not.toBeNull();
    fireEvent.click(panel() as HTMLElement);
    expect(panel()).toBeNull();

    fireEvent.click(bell);
    fireEvent.click(bell);
    expect(panel()).toBeNull();

    fireEvent.click(bell);
    fireEvent.keyDown(document, { key: "a" });
    expect(panel()).not.toBeNull();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(panel()).toBeNull();

    const help = screen.getByRole("button", { name: "Help" });
    fireEvent.click(help);
    fireEvent.pointerDown(screen.getByRole("menu", { name: "Help" }));
    expect(screen.getByRole("menu", { name: "Help" })).toBeInTheDocument();
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("menu", { name: "Help" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /Profile menu$/ }));
    expect(
      screen.getByRole("menu", { name: "Profile menu panel" }),
    ).toBeInTheDocument();
    fireEvent.pointerDown(document.body);
    expect(
      screen.queryByRole("menu", { name: "Profile menu panel" }),
    ).toBeNull();
  });

  it("dismisses the onboarding checklist and reopens it from help", () => {
    renderWithProviders(shell());
    fireEvent.click(screen.getByText("dismiss-checklist"));
    expect(screen.queryByText("dismiss-checklist")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Help" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Getting started" }));
    expect(screen.getByText("dismiss-checklist")).toBeInTheDocument();
    expect(screen.queryByRole("menu", { name: "Help" })).toBeNull();
  });

  it("keeps a dismissed checklist hidden", () => {
    mocks.onboardingDismissed = true;
    renderWithProviders(shell());
    expect(screen.queryByText("dismiss-checklist")).toBeNull();
  });

  it("closes the help center drawer", () => {
    renderWithProviders(shell());
    fireEvent.click(screen.getByRole("button", { name: "Help" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Help Center" }));
    const drawer = screen.getByRole("dialog", { name: "Help Center" });
    fireEvent.click(within(drawer).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog", { name: "Help Center" })).toBeNull();
  });
});
