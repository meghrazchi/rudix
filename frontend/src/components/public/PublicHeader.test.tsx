import { fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  isActiveNavHref,
  PublicHeader,
} from "@/components/public/PublicHeader";
import { PublicSolutionsMenu } from "@/components/public/PublicSolutionsMenu";
import enMessages from "@/i18n/messages/en.json";
import { resolvePublicSiteLinks } from "@/lib/public-site/links";

const pathnameMock = vi.fn(() => "/");

vi.mock("@/i18n/navigation", () => ({
  usePathname: () => pathnameMock(),
}));

vi.mock("@/components/public/PublicActionLink", () => ({
  PUBLIC_FOCUS_RING_CLASS: "",
  PublicActionLink: ({
    href,
    children,
    className,
    ariaLabel,
    ariaCurrent,
    onClick,
  }: {
    href: string;
    children: ReactNode;
    className?: string;
    ariaLabel?: string;
    ariaCurrent?: "page";
    onClick?: () => void;
  }) => (
    <a
      href={href}
      className={className}
      aria-label={ariaLabel}
      aria-current={ariaCurrent}
      onClick={onClick}
    >
      {children}
    </a>
  ),
}));

vi.mock("@/components/i18n/LanguageSwitcher", () => ({
  LanguageSwitcher: () => <div data-testid="language-switcher" />,
}));

function renderHeader() {
  return render(
    <NextIntlClientProvider locale="en" messages={enMessages}>
      <PublicHeader links={resolvePublicSiteLinks()} />
    </NextIntlClientProvider>,
  );
}

describe("isActiveNavHref", () => {
  it("matches the page itself and its sub-pages only", () => {
    expect(isActiveNavHref("/solutions", "/solutions")).toBe(true);
    expect(isActiveNavHref("/solutions/hr", "/solutions")).toBe(true);
    expect(isActiveNavHref("/solutions-extra", "/solutions")).toBe(false);
    expect(isActiveNavHref("/pricing", "/solutions")).toBe(false);
    expect(isActiveNavHref("/", "/")).toBe(false);
    expect(isActiveNavHref("/docs", "https://docs.example.com")).toBe(false);
  });
});

describe("PublicHeader", () => {
  beforeEach(() => {
    pathnameMock.mockReturnValue("/");
  });

  it("renders the four primary nav items plus login and demo", () => {
    renderHeader();
    const nav = screen.getByRole("navigation", { name: "Primary navigation" });

    expect(
      within(nav)
        .getAllByRole("link")
        .map((link) => link.textContent?.replace("expand_more", "").trim()),
    ).toEqual(["Product", "Solutions", "Security", "Pricing"]);
    expect(screen.getByRole("link", { name: "Login" })).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Request Demo" }),
    ).toBeInTheDocument();
  });

  it("reveals departmental solution links when hovering Solutions", () => {
    renderHeader();
    const nav = screen.getByRole("navigation", { name: "Primary navigation" });
    const solutionsLink = within(nav).getByRole("link", {
      name: /Solutions/,
    });

    fireEvent.mouseEnter(solutionsLink.parentElement as HTMLElement);

    expect(
      within(nav).getByRole("link", { name: "Internal Knowledge" }),
    ).toHaveAttribute("href", "/solutions/internal-knowledge");
    expect(within(nav).getByRole("link", { name: "Legal" })).toHaveAttribute(
      "href",
      "/solutions/legal",
    );
    expect(
      within(nav).getByRole("link", { name: "Risk & Audit" }),
    ).toHaveAttribute("href", "/solutions/risk-audit");
    expect(
      within(nav).getByRole("link", { name: "Customer Success" }),
    ).toHaveAttribute("href", "/solutions/customer-success");
    expect(
      within(nav).getByRole("link", { name: "All Solutions" }),
    ).toHaveAttribute("href", "/solutions");
  });

  it("marks the current section, including sub-pages, with aria-current", () => {
    pathnameMock.mockReturnValue("/solutions/hr");
    renderHeader();
    const nav = screen.getByRole("navigation", { name: "Primary navigation" });

    expect(
      within(nav).getByRole("link", { name: /Solutions/ }),
    ).toHaveAttribute("aria-current", "page");
    expect(
      within(nav).getByRole("link", { name: "Pricing" }),
    ).not.toHaveAttribute("aria-current");
  });

  it("marks the current page in the mobile menu", () => {
    pathnameMock.mockReturnValue("/pricing");
    renderHeader();
    fireEvent.click(
      screen.getByRole("button", { name: "Open navigation menu" }),
    );
    const mobileNav = screen.getByRole("navigation", {
      name: "Mobile navigation",
    });

    expect(
      within(mobileNav).getByRole("link", { name: "Pricing" }),
    ).toHaveAttribute("aria-current", "page");
  });

  it("renders a blurred page backdrop while either menu is open", () => {
    renderHeader();
    expect(screen.queryByTestId("public-menu-backdrop")).toBeNull();

    const nav = screen.getByRole("navigation", { name: "Primary navigation" });
    const solutionsLink = within(nav).getByRole("link", {
      name: /Solutions/,
    });
    fireEvent.mouseEnter(solutionsLink.parentElement as HTMLElement);
    expect(screen.getByTestId("public-menu-backdrop")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("public-menu-backdrop"));
    expect(screen.queryByTestId("public-menu-backdrop")).toBeNull();

    fireEvent.click(
      screen.getByRole("button", { name: "Open navigation menu" }),
    );
    expect(screen.getByTestId("public-menu-backdrop")).toBeInTheDocument();
  });

  it("handles mouse leave, focus/blur, Escape, and link clicks in Solutions menu", () => {
    renderHeader();
    const nav = screen.getByRole("navigation", { name: "Primary navigation" });
    const solutionsLink = within(nav).getByRole("link", {
      name: /Solutions/,
    });
    const menuContainer = solutionsLink.parentElement as HTMLElement;

    // Open via hover, close via mouse leave
    fireEvent.mouseEnter(menuContainer);
    expect(within(nav).getByRole("link", { name: "HR" })).toBeInTheDocument();
    fireEvent.mouseLeave(menuContainer);
    expect(within(nav).queryByRole("link", { name: "HR" })).toBeNull();

    // Open via focus, ignore blur staying inside, close on blur outside
    fireEvent.focus(menuContainer);
    const hrLink = within(nav).getByRole("link", { name: "HR" });
    fireEvent.blur(menuContainer, { relatedTarget: hrLink });
    expect(within(nav).getByRole("link", { name: "HR" })).toBeInTheDocument();
    fireEvent.blur(menuContainer, { relatedTarget: document.body });
    expect(within(nav).queryByRole("link", { name: "HR" })).toBeNull();

    // Open via focus, ignore non-Escape key, close on Escape
    fireEvent.focus(menuContainer);
    fireEvent.keyDown(document, { key: "Enter" });
    expect(within(nav).getByRole("link", { name: "HR" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(within(nav).queryByRole("link", { name: "HR" })).toBeNull();

    // Clicking trigger, item link, and All Solutions link closes the menu
    fireEvent.mouseEnter(menuContainer);
    fireEvent.click(solutionsLink);
    expect(within(nav).queryByRole("link", { name: "HR" })).toBeNull();

    fireEvent.mouseEnter(menuContainer);
    fireEvent.click(within(nav).getByRole("link", { name: "HR" }));
    expect(within(nav).queryByRole("link", { name: "HR" })).toBeNull();

    fireEvent.mouseEnter(menuContainer);
    fireEvent.click(within(nav).getByRole("link", { name: "All Solutions" }));
    expect(within(nav).queryByRole("link", { name: "HR" })).toBeNull();
  });

  it("works in uncontrolled standalone mode", () => {
    render(
      <NextIntlClientProvider locale="en" messages={enMessages}>
        <PublicSolutionsMenu href="/solutions" label="Solutions" isActive />
      </NextIntlClientProvider>,
    );
    const trigger = screen.getByRole("link", { name: /Solutions/ });
    fireEvent.mouseEnter(trigger.parentElement as HTMLElement);
    expect(screen.getByRole("link", { name: "Legal" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("link", { name: "Legal" })).toBeNull();
  });
});
