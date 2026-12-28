import {
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { AnchorHTMLAttributes } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  pathname: "/documents",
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
  OnboardingChecklist: ({
    onCollapse,
    onDismiss,
  }: {
    onCollapse: () => void;
    onDismiss: () => void;
  }) => (
    <>
      <button type="button" onClick={onCollapse}>
        close-checklist
      </button>
      <button type="button" onClick={onDismiss}>
        dismiss-checklist
      </button>
    </>
  ),
}));
vi.mock("@/components/admin/ServiceStatusBanner", () => ({
  ServiceStatusBanner: () => null,
}));
vi.mock("@/components/workspace/WorkspaceSwitcherCard", () => ({
  WorkspaceSwitcherCard: () => <p>workspace-card</p>,
}));
// Both have their own tests and queries.
vi.mock("@/components/layout/shell/RecentChats", () => ({
  RecentChats: () => <section aria-label="Recent chats" />,
}));
vi.mock("@/components/layout/shell/ConnectedSources", () => ({
  ConnectedSources: () => null,
}));
vi.mock("@/lib/realtime/RealtimeProvider", () => ({
  RealtimeProvider: ({ children }: { children: React.ReactNode }) => children,
}));

import { AppShell } from "@/components/layout/AppShell";
import { PageHeader } from "@/components/ui/PageHeader";
import { getApiErrorMessage, normalizeApiError } from "@/lib/api/errors";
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

function shell(session: AuthenticatedSession = SESSION) {
  return (
    <AppShell session={session} onSignOut={vi.fn()}>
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

async function openSearch() {
  fireEvent.keyDown(document, { key: "k", metaKey: true });
  return screen.findByRole("dialog", {
    name: "Global search and quick navigation",
  });
}

function search(value: string) {
  fireEvent.change(
    screen.getByLabelText("Search across pages, documents, and chats"),
    { target: { value } },
  );
}

const helpButton = () =>
  within(screen.getByRole("banner")).getByRole("button", { name: "Help" });

const searchDialog = () =>
  screen.queryByRole("dialog", { name: "Global search and quick navigation" });

beforeEach(() => {
  localStorage.clear();
  mocks.pathname = "/documents";
  mocks.unread = 0;
  mocks.onboardingDismissed = false;
  mocks.trackPageView.mockReset();
  mocks.clearAuthSensitiveQueryState.mockReset();
  mocks.listDocuments.mockReset().mockResolvedValue({ items: [] });
  mocks.listChatSessions.mockReset().mockResolvedValue({ items: [] });
});

describe("AppShell navigation", () => {
  it("collapses the sidebar, persists it and expands again", () => {
    renderWithProviders(shell());
    expect(screen.getByText("workspace-card")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(localStorage.getItem("sidebar_collapsed")).toBe("true");
    expect(screen.queryByText("workspace-card")).toBeNull();
    expect(screen.queryByRole("region", { name: "Recent chats" })).toBeNull();
    const library = screen.getByRole("link", { name: "Library" });
    expect(library).toHaveTextContent("");
    expect(library).toHaveAttribute("title", "Library");
    expect(library).toHaveAttribute("aria-current", "page");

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

  it("names an unknown page after the product and does not track it", async () => {
    mocks.pathname = "/not-an-app-route";
    renderWithProviders(shell());
    expect(screen.getByRole("heading", { name: "Rudix" })).toBeInTheDocument();
    await waitFor(() =>
      expect(document.getElementById("a11y-announcer")).toHaveTextContent(
        "Navigated to Rudix",
      ),
    );
    expect(mocks.trackPageView).not.toHaveBeenCalled();
  });

  it.each([
    ["/chat", "chat", "chat"],
    ["/workspace/agent", "agentTasks", "chat"],
    ["/evaluations", "evaluations", "evaluations"],
    ["/connectors", "connectors", "connectors"],
    ["/admin/sources/connectors", "manageConnectors", "connectors"],
    ["/user/profile", "profile", "settings"],
    ["/admin", "adminOverview", "settings"],
    ["/documents/doc-1", "documents", "documents"],
    ["/knowledge", "savedAnswers", "documents"],
    ["/insights", "insights", "dashboard"],
  ])("tracks %s as %s in %s", (pathname, pageKey, featureArea) => {
    mocks.pathname = pathname;
    renderWithProviders(shell());
    expect(mocks.trackPageView).toHaveBeenCalledWith({
      pageKey,
      route: pathname,
      surface: "app",
      featureArea,
    });
  });

  it("clears cached data only when the organization changes", () => {
    const view = renderWithProviders(shell());
    view.rerender(shell({ ...SESSION, email: "x@example.com" }));
    expect(mocks.clearAuthSensitiveQueryState).not.toHaveBeenCalled();
    view.rerender(shell({ ...SESSION, organizationId: "org-2" }));
    expect(mocks.clearAuthSensitiveQueryState).toHaveBeenCalledTimes(1);
  });

  it("closes the mobile drawer from a link or backdrop but not from inside", async () => {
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
      within(drawer() as HTMLElement).getByRole("link", { name: "Library" }),
    );
    expect(drawer()).toBeNull();

    open();
    fireEvent.click(
      within(drawer() as HTMLElement).getByRole("button", { name: "Help" }),
    );
    expect(drawer()).toBeNull();
    expect(
      await screen.findByRole("dialog", { name: "Help Center" }),
    ).toBeInTheDocument();

    open();
    fireEvent.click(screen.getByTestId("sidebar-backdrop"));
    expect(drawer()).toBeNull();
  });

  it("lets a page header take over the page heading", () => {
    renderWithProviders(
      <AppShell session={SESSION} onSignOut={vi.fn()}>
        <PageHeader title="All documents" />
      </AppShell>,
    );
    expect(
      screen.getAllByRole("heading", { level: 1 }).map((h) => h.textContent),
    ).toEqual(["All documents"]);
  });

  it("does not let the chat page scroll as a whole", () => {
    mocks.pathname = "/chat";
    renderWithProviders(shell());
    expect(screen.getByRole("main")).toHaveClass("overflow-hidden");
  });

  it("skips the route announcement when the live region is not in the document", async () => {
    const detached = document.createElement("div");
    const view = renderWithProviders(shell(), { container: detached });
    await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
    expect(detached.querySelector("#a11y-announcer")?.textContent).toBe("");
    view.unmount();
  });
});

describe("AppShell command menu", () => {
  it("shows a loading message while results load", async () => {
    mocks.listDocuments.mockReturnValue(new Promise(() => undefined));
    renderWithProviders(shell());
    const dialog = await openSearch();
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
      const dialog = await openSearch();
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

  it("groups results and matches every word of the query", async () => {
    mocks.listDocuments.mockResolvedValue({
      items: [
        doc("d1", "zeta-ok.pdf", "indexed"),
        doc("d2", "zeta-bad.pdf", "failed"),
      ],
    });
    mocks.listChatSessions.mockResolvedValue({
      items: [chat("s1", "zeta questions"), chat("s2", null)],
    });
    renderWithProviders(shell());
    const dialog = await openSearch();
    const recent = await within(dialog).findByRole("region", {
      name: "Recent documents",
    });
    expect(within(recent).getAllByRole("link")).toHaveLength(2);
    expect(within(dialog).getByText("Untitled session")).toBeInTheDocument();

    search("zeta");
    expect(within(dialog).queryByRole("region", { name: "Pages" })).toBeNull();
    expect(
      within(dialog).getByRole("link", { name: /zeta-ok\.pdf.*PDF, indexed/ }),
    ).toHaveAttribute("href", "/documents/d1");
    expect(
      within(dialog).getByRole("link", { name: /zeta questions/ }),
    ).toHaveAttribute("href", "/chat?session_id=s1");
    expect(within(dialog).queryByText("Untitled session")).toBeNull();
  });

  it("finds admin pages by synonym for those who can open them", async () => {
    renderWithProviders(shell({ ...SESSION, role: "admin" }));
    let dialog = await openSearch();
    expect(
      within(dialog).queryByRole("link", { name: /Admin console/ }),
    ).toBeNull();
    search("scim");
    expect(
      within(dialog).getByRole("link", { name: /Single sign-on/ }),
    ).toHaveTextContent("Admin console / People");
    search("attention");
    expect(
      await within(dialog).findByRole("link", { name: /^Overview/ }),
    ).toHaveAttribute("href", "/admin");
    cleanup();

    renderWithProviders(shell());
    dialog = await openSearch();
    search("scim");
    expect(
      await within(dialog).findByText(/^No matching results/),
    ).toBeInTheDocument();
  });

  it("moves through the results with the arrow keys", async () => {
    renderWithProviders(shell());
    const dialog = await openSearch();
    const input = screen.getByLabelText(
      "Search across pages, documents, and chats",
    );
    await waitFor(() => expect(input).toHaveFocus());
    const links = within(dialog).getAllByRole("link");
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(links[0]).toHaveFocus();
    fireEvent.keyDown(links[0], { key: "a" });
    expect(links[0]).toHaveFocus();
    fireEvent.keyDown(links[0], { key: "ArrowUp" });
    expect(input).toHaveFocus();
    fireEvent.keyDown(input, { key: "ArrowUp" });
    expect(links.at(-1)).toHaveFocus();
  });

  it("filters by status only for a single status-like token", async () => {
    renderWithProviders(shell());
    await openSearch();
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

  it("asks for nothing a narrow role may not read", async () => {
    renderWithProviders(shell({ ...SESSION, role: "billing_admin" }));
    await openSearch();
    await Promise.resolve();
    expect(mocks.listDocuments).not.toHaveBeenCalled();
    expect(mocks.listChatSessions).not.toHaveBeenCalled();
  });

  it("closes from inside controls, results and the backdrop", async () => {
    mocks.listDocuments.mockResolvedValue({
      items: [doc("d1", "plan.pdf", "indexed")],
    });
    mocks.listChatSessions.mockResolvedValue({
      items: [chat("s1", "Planning")],
    });
    renderWithProviders(shell());

    let dialog = await openSearch();
    fireEvent.click(dialog);
    expect(searchDialog()).not.toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Esc" }));
    expect(searchDialog()).toBeNull();

    for (const name of [/^Documents/, /plan\.pdf/, /Planning/]) {
      dialog = await openSearch();
      fireEvent.click(await within(dialog).findByRole("link", { name }));
      expect(searchDialog()).toBeNull();
    }

    dialog = await openSearch();
    fireEvent.click(screen.getByTestId("command-backdrop"));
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

    const help = helpButton();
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

  it("offers the first steps in the sidebar and never opens them itself", async () => {
    renderWithProviders(shell());
    const offer = () =>
      screen.queryByRole("button", { name: "Getting started" });
    expect(screen.queryByText("dismiss-checklist")).toBeNull();

    fireEvent.click(offer() as HTMLElement);
    fireEvent.click(await screen.findByText("close-checklist"));
    expect(screen.queryByText("dismiss-checklist")).toBeNull();

    fireEvent.click(offer() as HTMLElement);
    fireEvent.click(screen.getByText("dismiss-checklist"));
    expect(screen.queryByText("dismiss-checklist")).toBeNull();
    expect(offer()).toBeNull();
  });

  it("opens dismissed first steps again from help", () => {
    mocks.onboardingDismissed = true;
    renderWithProviders(shell());
    expect(
      screen.queryByRole("button", { name: "Getting started" }),
    ).toBeNull();
    fireEvent.click(helpButton());
    fireEvent.click(screen.getByRole("menuitem", { name: "Getting started" }));
    expect(screen.getByText("dismiss-checklist")).toBeInTheDocument();
    expect(screen.queryByRole("menu", { name: "Help" })).toBeNull();
  });

  it("closes the help center drawer", async () => {
    renderWithProviders(shell());
    fireEvent.click(helpButton());
    fireEvent.click(screen.getByRole("menuitem", { name: "Help Center" }));
    const drawer = await screen.findByRole("dialog", { name: "Help Center" });
    fireEvent.click(within(drawer).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog", { name: "Help Center" })).toBeNull();
  });
});
