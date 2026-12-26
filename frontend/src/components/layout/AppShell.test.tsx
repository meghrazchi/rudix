import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AppShell } from "@/components/layout/AppShell";
import type { AuthenticatedSession } from "@/lib/auth-session";
import * as chatApi from "@/lib/api/chat";
import * as documentsApi from "@/lib/api/documents";

vi.mock("next/navigation", () => ({
  usePathname: () => "/insights",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

function renderShell({
  session,
  onSignOut = vi.fn(),
}: {
  session: AuthenticatedSession;
  onSignOut?: () => void;
}) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <AppShell session={session} onSignOut={onSignOut}>
        <div>Page content</div>
      </AppShell>
    </QueryClientProvider>,
  );
}

const helpMenuButton = () =>
  within(screen.getByRole("banner")).getByRole("button", { name: "Help" });

describe("AppShell top bar menus", () => {
  const originalEnv = { ...process.env };

  beforeEach(() => {
    process.env = {
      ...originalEnv,
      NEXT_PUBLIC_HELP_DOCS_URL: "https://docs.example.com",
      NEXT_PUBLIC_HELP_CHANGELOG_URL: "https://changelog.example.com",
      NEXT_PUBLIC_HELP_SUPPORT_URL: "https://support.example.com",
      NEXT_PUBLIC_HELP_SHORTCUTS_URL: "/shortcuts",
      NEXT_PUBLIC_HELP_README_URL: "https://github.com/example/project#readme",
      NEXT_PUBLIC_TOPBAR_NOTIFICATIONS_URL: "",
    };
    vi.spyOn(documentsApi, "listDocuments").mockResolvedValue({
      items: [
        {
          document_id: "doc-1",
          filename: "Retention Policy.pdf",
          file_type: "pdf",
          status: "indexed",
          page_count: 12,
          chunk_count: 40,
          error_message: null,
          error_details: null,
          created_at: "2026-05-20T10:00:00Z",
          updated_at: "2026-05-20T10:05:00Z",
        },
      ],
      total: 1,
      limit: 80,
      offset: 0,
      status: null,
      sort_by: "updated_at",
      sort_order: "desc",
    });
    vi.spyOn(chatApi, "listChatSessions").mockResolvedValue({
      items: [
        {
          session_id: "session-1",
          title: "Retention policy questions",
          message_count: 6,
          created_at: "2026-05-20T09:00:00Z",
          updated_at: "2026-05-20T09:30:00Z",
        },
      ],
      total: 1,
      limit: 40,
      offset: 0,
    });
  });

  afterEach(() => {
    process.env = originalEnv;
    document.documentElement.dir = "ltr";
    vi.restoreAllMocks();
  });

  it("names shell controls from their visible text plus a hidden hint", () => {
    renderShell({
      session: {
        userId: "user-1",
        email: "admin@example.com",
        role: "owner",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-1",
      },
    });

    // Workspace switcher: visible organisation and role, then the hint.
    const workspace = screen.getByRole("button", {
      name: /Org One.*Open workspace menu$/,
    });
    expect(workspace).not.toHaveAttribute("aria-label");
    expect(workspace).toHaveTextContent("Org One");
    // Search: the hidden name plus the placeholder, icon only on small screens.
    expect(
      screen.getByRole("button", { name: "Open global search" }),
    ).toHaveTextContent("Search knowledge base...");
    // Profile button: no aria-label override, hint after the visible initials.
    const profile = screen.getByRole("button", { name: /Profile menu$/ });
    expect(profile).not.toHaveAttribute("aria-label");
    expect(profile.textContent).toMatch(/\S+\s*Profile menu$/);
  });

  it("shows profile context and runs logout action from profile menu", async () => {
    const onSignOut = vi.fn();
    renderShell({
      onSignOut,
      session: {
        userId: "user-1",
        email: "admin@example.com",
        role: "owner",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-1",
      },
    });

    const profileButton = screen.getByRole("button", { name: /Profile menu$/ });
    profileButton.focus();
    await userEvent.keyboard("{Enter}");

    expect(await screen.findByText("admin")).toBeInTheDocument();
    expect(screen.getByText("admin@example.com")).toBeInTheDocument();
    expect(screen.getByText("Org One, Owner")).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /Profile/i })).toHaveAttribute(
      "href",
      "/user/profile",
    );
    expect(
      screen.getByRole("menuitem", { name: "Admin console" }),
    ).toHaveAttribute("href", "/admin");

    await userEvent.click(screen.getByRole("menuitem", { name: "Sign out" }));
    expect(onSignOut).toHaveBeenCalledTimes(1);
  });

  it("keeps the profile dropdown viewport-safe in RTL", async () => {
    document.documentElement.dir = "rtl";
    renderShell({
      session: {
        userId: "user-1",
        email: "admin@example.com",
        role: "owner",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-1",
      },
    });

    await userEvent.click(
      screen.getByRole("button", { name: /Profile menu$/ }),
    );

    const menu = screen.getByRole("menu", { name: "Profile menu panel" });
    expect(menu).toHaveClass("end-0");
    expect(menu.className).toContain("calc(100vw-1.5rem)");
  });

  it("shows help menu with in-app actions and external links", async () => {
    renderShell({
      session: {
        userId: "user-2",
        email: "member@example.com",
        role: "member",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-2",
      },
    });

    const helpButton = helpMenuButton();
    await userEvent.click(helpButton);

    // In-app buttons
    const helpCenterItem = await screen.findByRole("menuitem", {
      name: "Help Center",
    });
    expect(helpCenterItem).toBeInTheDocument();
    expect(
      screen.getByRole("menuitem", { name: /Keyboard shortcuts/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("menuitem", { name: "Getting started" }),
    ).toBeInTheDocument();
    // External links (shortcuts URL is now in-app so not rendered as link)
    expect(
      screen.getByRole("menuitem", { name: "Documentation" }),
    ).toHaveAttribute("href", "https://docs.example.com");
    expect(screen.getByRole("menuitem", { name: "Changelog" })).toHaveAttribute(
      "href",
      "https://changelog.example.com",
    );
    expect(screen.getByRole("menuitem", { name: "Support" })).toHaveAttribute(
      "href",
      "https://support.example.com",
    );
    expect(
      screen.getByRole("menuitem", { name: "Project README" }),
    ).toHaveAttribute("href", "https://github.com/example/project#readme");
    // Shortcuts external link is suppressed in favour of in-app modal
    expect(
      screen.queryByRole("link", { name: "Keyboard shortcuts" }),
    ).not.toBeInTheDocument();
  });

  it("opens keyboard shortcuts modal from help menu", async () => {
    renderShell({
      session: {
        userId: "user-2b",
        email: "member@example.com",
        role: "member",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-2b",
      },
    });

    await userEvent.click(helpMenuButton());
    await userEvent.click(
      await screen.findByRole("menuitem", { name: /Keyboard shortcuts/i }),
    );

    expect(
      await screen.findByRole("dialog", { name: "Keyboard shortcuts" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Navigation")).toBeInTheDocument();
  });

  it("opens and closes the keyboard shortcuts modal via the ? key", async () => {
    renderShell({
      session: {
        userId: "user-shortcuts",
        email: "member@example.com",
        role: "member",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-shortcuts",
      },
    });

    // ? key on document body opens the modal
    fireEvent.keyDown(document, { key: "?" });

    expect(
      await screen.findByRole("dialog", { name: "Keyboard shortcuts" }),
    ).toBeInTheDocument();

    // Escape closes it
    await userEvent.keyboard("{Escape}");
    await waitFor(() => {
      expect(
        screen.queryByRole("dialog", { name: "Keyboard shortcuts" }),
      ).not.toBeInTheDocument();
    });
  });

  it("does not open shortcuts modal when ? is typed in an input", async () => {
    renderShell({
      session: {
        userId: "user-shortcuts-input",
        email: "member@example.com",
        role: "member",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-shortcuts-input",
      },
    });

    // Open the command menu so a real text input is in the DOM
    fireEvent.keyDown(document, { key: "k", ctrlKey: true });
    const input = await screen.findByPlaceholderText(
      "Search knowledge base...",
    );
    fireEvent.keyDown(input, { key: "?" });

    expect(
      screen.queryByRole("dialog", { name: "Keyboard shortcuts" }),
    ).not.toBeInTheDocument();
  });

  it("opens help center drawer from help menu", async () => {
    renderShell({
      session: {
        userId: "user-hc",
        email: "member@example.com",
        role: "member",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-hc",
      },
    });

    await userEvent.click(helpMenuButton());
    await userEvent.click(
      await screen.findByRole("menuitem", { name: "Help Center" }),
    );

    const drawer = await screen.findByRole("dialog", { name: "Help Center" });
    expect(drawer).toBeInTheDocument();
    expect(
      screen.getByPlaceholderText("Search help topics…"),
    ).toBeInTheDocument();
    // Should show topics
    expect(screen.getByText("Upload documents")).toBeInTheDocument();
    expect(screen.getByText("Ask questions")).toBeInTheDocument();
  });

  it("opens and closes the mobile navigation drawer with keyboard support", async () => {
    renderShell({
      session: {
        userId: "user-3",
        email: "member@example.com",
        role: "member",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-3",
      },
    });

    await userEvent.click(
      screen.getByRole("button", { name: "Open navigation menu" }),
    );
    const drawer = await screen.findByRole("dialog", {
      name: "Navigation menu",
    });
    expect(drawer).toBeInTheDocument();

    const closeButton = screen.getByRole("button", {
      name: "Close navigation menu",
    });
    await waitFor(() => {
      expect(closeButton).toHaveFocus();
    });

    await userEvent.keyboard("{Escape}");
    await waitFor(() => {
      expect(
        screen.queryByRole("dialog", { name: "Navigation menu" }),
      ).not.toBeInTheDocument();
    });
  });

  it("opens command menu via keyboard shortcut and renders quick results", async () => {
    renderShell({
      session: {
        userId: "user-4",
        email: "member@example.com",
        role: "member",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-4",
      },
    });

    fireEvent.keyDown(document, { key: "k", ctrlKey: true });

    const dialog = await screen.findByRole("dialog", {
      name: "Global search and quick navigation",
    });
    expect(
      within(dialog).getByRole("link", { name: /^Documents/i }),
    ).toHaveAttribute("href", "/documents");
    expect(
      await within(dialog).findByRole("link", {
        name: /Retention Policy\.pdf/i,
      }),
    ).toHaveAttribute("href", "/documents/doc-1");
    expect(
      within(dialog).getByRole("link", { name: /Retention policy questions/i }),
    ).toHaveAttribute("href", "/chat?session_id=session-1");
  });

  it("hides admin quick navigation results for non-admin users", async () => {
    renderShell({
      session: {
        userId: "user-5",
        email: "member@example.com",
        role: "member",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-5",
      },
    });

    await userEvent.click(
      screen.getByRole("button", { name: "Open global search" }),
    );
    await userEvent.type(
      screen.getByRole("searchbox", {
        name: "Search across pages, documents, and chats",
      }),
      "admin",
    );

    expect(
      screen.queryByRole("link", { name: /admin console/i }),
    ).not.toBeInTheDocument();
    expect(
      await screen.findByText(
        "No matching results. Try a filename, status, chat title, or page name.",
      ),
    ).toBeInTheDocument();
  });
});
