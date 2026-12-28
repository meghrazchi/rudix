import { fireEvent, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ pathname: "/admin/people/roles" }));

vi.mock("next/navigation", () => ({
  usePathname: () => mocks.pathname,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/components/workspace/WorkspaceSwitcherCard", () => ({
  WorkspaceSwitcherCard: () => <p>workspace-card</p>,
}));
vi.mock("@/components/layout/shell/RecentChats", () => ({
  RecentChats: () => <section aria-label="Recent chats" />,
}));
vi.mock("@/components/layout/shell/ConnectedSources", () => ({
  ConnectedSources: ({ canManage }: { canManage: boolean }) => (
    <p>{canManage ? "sources-managed" : "sources-read-only"}</p>
  ),
}));

import { Breadcrumb } from "@/components/layout/shell/Breadcrumb";
import { SectionTabs } from "@/components/layout/shell/SectionTabs";
import { DesktopSidebar } from "@/components/layout/shell/Sidebar";
import { useNavigation } from "@/components/layout/shell/use-navigation";
import type { AppRole, AuthenticatedSession } from "@/lib/auth-session";
import { renderWithProviders } from "@/test/render";

function Frame({
  role,
  collapsed = false,
}: {
  role: AppRole;
  collapsed?: boolean;
}) {
  const session: AuthenticatedSession = {
    userId: "u1",
    email: "u@example.com",
    role,
    organizationId: "org-1",
    organizationName: "Org",
  };
  const navigation = useNavigation(session);
  return (
    <>
      <DesktopSidebar
        navigation={navigation}
        session={session}
        collapsed={collapsed}
        onOpenHelp={vi.fn()}
        onToggle={vi.fn()}
      />
      <Breadcrumb navigation={navigation} pageOwnsHeading={false} />
      <SectionTabs navigation={navigation} />
    </>
  );
}

const show = (role: AppRole = "owner", collapsed = false) =>
  renderWithProviders(<Frame role={role} collapsed={collapsed} />);
const sidebar = () =>
  screen.getByRole("navigation", { name: "Admin navigation" });
const linkNames = (container: HTMLElement) =>
  within(container)
    .getAllByRole("link")
    .map((link) => link.textContent);

beforeEach(() => {
  mocks.pathname = "/admin/people/roles";
});

describe("admin sidebar", () => {
  it("replaces the user sidebar and opens the group of the page", () => {
    show();
    expect(screen.getByRole("link", { name: "Back to chat" })).toHaveAttribute(
      "href",
      "/chat",
    );
    expect(screen.queryByRole("region", { name: "Recent chats" })).toBeNull();
    expect(linkNames(sidebar())).toEqual([
      "Overview",
      "Members",
      "Roles and access",
      "Access checker",
      "Single sign-on",
    ]);
    expect(
      within(sidebar()).getByRole("link", { name: "Roles and access" }),
    ).toHaveAttribute("aria-current", "page");
    expect(within(sidebar()).getAllByRole("button")).toHaveLength(8);
  });

  it("opens and closes groups", () => {
    show();
    const people = screen.getByRole("button", { name: "People" });
    expect(people).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(people);
    expect(people).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("link", { name: "Members" })).toBeNull();
    fireEvent.click(people);
    expect(screen.getByRole("link", { name: "Members" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Security" }));
    expect(screen.getByRole("link", { name: "Audit log" })).toHaveAttribute(
      "href",
      "/admin/security/audit-log",
    );
  });

  it("finds pages by synonym and says when nothing matches", () => {
    show();
    const search = screen.getByRole("searchbox", { name: "Find a setting" });
    fireEvent.change(search, { target: { value: "saml" } });
    expect(linkNames(sidebar())).toEqual(["Single sign-on"]);
    fireEvent.change(search, { target: { value: "qqq " } });
    expect(within(sidebar()).getByRole("status")).toHaveTextContent(
      "No page matches “qqq”",
    );
    fireEvent.change(search, { target: { value: "  " } });
    expect(within(sidebar()).getAllByRole("button")).toHaveLength(8);
  });

  it("opens every group of a narrow role", () => {
    mocks.pathname = "/admin";
    show("developer");
    expect(linkNames(sidebar())).toEqual([
      "Overview",
      "API keys",
      "Service accounts",
      "Webhooks",
    ]);
  });

  it("shows one icon per group when collapsed", () => {
    show("owner", true);
    expect(screen.queryByRole("searchbox")).toBeNull();
    expect(
      screen.getByRole("link", { name: "Back to chat" }),
    ).toHaveTextContent("");
    expect(within(sidebar()).getAllByRole("link")).toHaveLength(9);
    expect(
      within(sidebar()).getByRole("link", { name: "People" }),
    ).toHaveAttribute("aria-current", "page");
  });
});

describe("user sidebar", () => {
  it("puts connectors right below chat, then the other areas", () => {
    mocks.pathname = "/chat";
    show("admin");
    const nav = screen.getByRole("navigation", { name: "Main navigation" });
    expect(linkNames(nav)).toEqual([
      "Chat",
      "Connectors",
      "Library",
      "Saved answers",
      "Agent tasks",
      "Insights",
      "Quality",
    ]);
    expect(screen.getByText("sources-managed")).toBeInTheDocument();
    expect(
      screen.getByRole("region", { name: "Recent chats" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Admin console" }),
    ).toBeInTheDocument();
  });

  it("has no quality or admin entry for a member", () => {
    mocks.pathname = "/chat";
    show("member");
    expect(screen.queryByRole("link", { name: "Quality" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Admin console" })).toBeNull();
    expect(screen.getByText("sources-read-only")).toBeInTheDocument();
  });

  it("offers no chat to a role without it", () => {
    mocks.pathname = "/user/profile";
    show("billing_admin");
    expect(screen.queryByRole("link", { name: "New chat" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Recent chats" })).toBeNull();
    expect(
      screen.getByRole("link", { name: "Admin console" }),
    ).toBeInTheDocument();
  });

  it("announces a new chat so that an open chat page starts over", () => {
    mocks.pathname = "/chat";
    const listener = vi.fn();
    window.addEventListener("rudix:new-chat", listener);
    show("member", true);
    fireEvent.click(screen.getByRole("link", { name: "New chat" }));
    expect(listener).toHaveBeenCalledTimes(1);
    window.removeEventListener("rudix:new-chat", listener);
  });
});

describe("breadcrumb and section tabs", () => {
  const trail = () => {
    const nav = screen.queryByRole("navigation", { name: "Location" });
    return nav
      ? within(nav)
          .getAllByRole("listitem")
          .map((item) => item.textContent?.replace("/", ""))
      : [];
  };

  it.each([
    ["/admin/people/roles", ["Admin console", "People"], "Roles and access"],
    ["/admin", [], "Overview"],
    ["/admin/unknown", ["Admin console"], "Admin console"],
    ["/documents", ["Library"], "Documents"],
    ["/chat", [], "Chat"],
    ["/nowhere", [], "Rudix"],
  ])("%s", (pathname, parents, title) => {
    mocks.pathname = pathname;
    show();
    expect(trail()).toEqual(parents);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(title);
  });

  it("shows tabs only for an area with more than one page", () => {
    mocks.pathname = "/collections";
    const view = show("member");
    const tabs = screen.getByRole("navigation", { name: "Pages in Library" });
    expect(linkNames(tabs)).toEqual([
      "Documents",
      "Collections",
      "Knowledge graph",
    ]);
    expect(
      within(tabs).getByRole("link", { name: "Collections" }),
    ).toHaveAttribute("aria-current", "page");
    view.unmount();

    mocks.pathname = "/knowledge";
    show("member");
    expect(screen.queryByRole("navigation", { name: /Pages in/ })).toBeNull();
  });
});
