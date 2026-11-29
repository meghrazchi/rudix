import { act, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { forwardRef, type ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PublicHeader } from "@/components/public/PublicHeader";
import enMessages from "@/i18n/messages/en.json";
import { resolvePublicSiteLinks } from "@/lib/public-site/links";

vi.mock("@/i18n/navigation", () => ({
  usePathname: () => "/",
}));

vi.mock("@/components/public/PublicActionLink", () => ({
  PUBLIC_FOCUS_RING_CLASS: "",
  PublicActionLink: forwardRef<
    HTMLAnchorElement,
    {
      href: string;
      children: ReactNode;
      className?: string;
      ariaLabel?: string;
      onClick?: () => void;
    }
  >(function MockLink({ href, children, className, ariaLabel, onClick }, ref) {
    return (
      <a
        href={href}
        className={className}
        aria-label={ariaLabel}
        onClick={onClick}
        ref={ref}
      >
        {children}
      </a>
    );
  }),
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

function openMenu() {
  fireEvent.click(screen.getByRole("button", { name: "Open navigation menu" }));
  return screen.getByRole("navigation", { name: "Mobile navigation" });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("PublicHeader mobile menu", () => {
  it("focuses the first mobile link when opened and toggles the label", () => {
    renderHeader();
    const nav = openMenu();
    const first = nav.querySelector("a") as HTMLAnchorElement;
    expect(first).toHaveFocus();
    expect(
      screen.getByRole("button", { name: "Close navigation menu" }),
    ).toHaveAttribute("aria-expanded", "true");
  });

  it("closes on the toggle button", () => {
    renderHeader();
    openMenu();
    fireEvent.click(
      screen.getByRole("button", { name: "Close navigation menu" }),
    );
    expect(
      screen.queryByRole("navigation", { name: "Mobile navigation" }),
    ).toBeNull();
  });

  it("closes on Escape and returns focus to the menu button", () => {
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      cb(0);
      return 0;
    });
    renderHeader();
    openMenu();
    fireEvent.keyDown(document, { key: "Enter" });
    expect(
      screen.getByRole("navigation", { name: "Mobile navigation" }),
    ).toBeInTheDocument();
    act(() => {
      fireEvent.keyDown(document, { key: "Escape" });
    });
    expect(
      screen.queryByRole("navigation", { name: "Mobile navigation" }),
    ).toBeNull();
    expect(
      screen.getByRole("button", { name: "Open navigation menu" }),
    ).toHaveFocus();
  });

  it.each(["Product", "Login", "Request Demo"])(
    "closes after choosing %s in the mobile menu",
    (name) => {
      renderHeader();
      const nav = openMenu();
      const links = Array.from(nav.parentElement!.querySelectorAll("a"));
      const target = links.find((a) => a.textContent === name)!;
      fireEvent.click(target);
      expect(
        screen.queryByRole("navigation", { name: "Mobile navigation" }),
      ).toBeNull();
    },
  );
});
