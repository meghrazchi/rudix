import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  PUBLIC_FOCUS_RING_CLASS,
  PublicActionLink,
} from "@/components/public/PublicActionLink";
import { PublicMarketingLayout } from "@/components/public/PublicMarketingLayout";
import enMessages from "@/i18n/messages/en.json";

const mocks = vi.hoisted(() => ({
  pathname: "/" as string | null,
  trackPageView: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => mocks.pathname,
}));
vi.mock("@/i18n/navigation", () => ({
  usePathname: () => mocks.pathname ?? "/",
  Link: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: ReactNode;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock("@/lib/analytics", () => ({
  trackPageView: mocks.trackPageView,
}));
vi.mock("@/components/public/PublicHeader", () => ({
  PublicHeader: () => <header data-testid="header" />,
}));
vi.mock("@/components/public/PublicFooter", () => ({
  PublicFooter: () => <footer data-testid="footer" />,
}));

beforeEach(() => {
  mocks.trackPageView.mockReset();
  mocks.pathname = "/";
});

describe("PublicActionLink", () => {
  it("uses only the focus ring class when no className is given", () => {
    render(<PublicActionLink href="/pricing">Pricing</PublicActionLink>);
    const link = screen.getByRole("link", { name: "Pricing" });
    expect(link).toHaveAttribute("href", "/pricing");
    expect(link.className).toBe(PUBLIC_FOCUS_RING_CLASS);
  });

  it("opens external links in a new tab without opener access", () => {
    render(
      <PublicActionLink
        href="https://example.com"
        className="x"
        ariaLabel="Ext"
      >
        Ext
      </PublicActionLink>,
    );
    const link = screen.getByRole("link", { name: "Ext" });
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noreferrer noopener");
    expect(link.className.startsWith("x ")).toBe(true);
  });
});

describe("PublicMarketingLayout", () => {
  function renderLayout(props: { pageLabel?: string } = {}) {
    return render(
      <NextIntlClientProvider locale="en" messages={enMessages}>
        <PublicMarketingLayout {...props}>
          <p>Body</p>
        </PublicMarketingLayout>
      </NextIntlClientProvider>,
    );
  }

  it("tracks the page view for the current path", () => {
    mocks.pathname = "/pricing";
    renderLayout({ pageLabel: "Pricing page" });
    expect(mocks.trackPageView).toHaveBeenCalledWith({
      pageKey: "/pricing",
      route: "/pricing",
      surface: "public",
      featureArea: "public",
    });
    expect(
      screen.getByRole("main", { name: "Pricing page" }),
    ).toHaveTextContent("Body");
  });

  it("falls back to the page label and root route without a pathname", () => {
    mocks.pathname = null;
    renderLayout({ pageLabel: "Landing" });
    expect(mocks.trackPageView).toHaveBeenCalledWith({
      pageKey: "Landing",
      route: "/",
      surface: "public",
      featureArea: "public",
    });
  });

  it("uses the default page label", () => {
    mocks.pathname = null;
    renderLayout();
    expect(
      screen.getByRole("main", { name: "Public marketing content" }),
    ).toBeInTheDocument();
  });
});
